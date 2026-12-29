import secrets
import json
from pathlib import Path
from os import getenv
from typing import Annotated, Literal

from fastapi import Depends, FastAPI, Header, HTTPException, Query, Request, Response
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import BaseModel, ConfigDict, Field, model_validator
from datetime import date, datetime, timedelta

from sqlalchemy import func, select
from sqlalchemy.orm import Session, selectinload

from .auth_service import resolve_session
from .account_api import router as account_router
from .application.purchase_budget import Budget, Offer
from .application.recipes import (
    GenerateRecipeCommand,
    requested_difficulty_range,
    IngredientMismatch,
    RecipeRequestError,
    RecipeSafetyCheckError,
    generate_recipe as generate_recipe_use_case,
)
from .application.refinement import RefineRecipeCommand, refine_recipe as refine_recipe_use_case
from .database import get_db
from .generator import (
    DemoRecipeGenerator,
    RecipeDraft,
    RecipeIngredient,
    RecipeGenerationError,
    RecipeRefusedError,
    RecipeStep,
    configured_recipe_generator,
)
from .generation_runner import GenerationBusy, GenerationRunner, GenerationTimedOut
from .models import OperationMetric, Profile, Recipe, RecipeIngredientRow, RecipeRating, User, utc_now
from .observability import RequestLoggingMiddleware, configure_logging
from .feedback_api import create_router as create_feedback_router
from .my_feedback_api import create_router as create_my_feedback_router
from .saved_labels_api import create_router as create_saved_labels_router
from .safety import check_ingredients
from .product_input_api import router as product_input_router
from .exclusion_reference_api import router as exclusion_reference_router
from .nutrition_api import router as nutrition_router
from .nutrition_api import EstimateRequest
from .nutrition import ProductNotFound, NutritionUnavailable
from .nutrition_store import SavedNutrition, read_settings, save_settings
from .recipe_imports import ImportOperationError, import_identity, imported_recipe, remember_import
from .recipe_library import library_conditions, library_order
from .book_suggestions import CANDIDATE_LIMIT, select_from_book
from .operation_metrics import measured_run, forget_metrics, metrics_lifespan, PresentationReceipt
from .product_activity import add_activity, acknowledge_presentation, activity_summary, RATING_FIELDS, lock_activity_owner
from .operation_report import OperationReport, operation_report
from .personalization import personal_context
from .recipe_ideas import FEEDBACK_LIMIT, RECENT_LIMIT, RecipeFeedback, feedback_preferences
from .recipe_review import JsonRecipeReviewer
from .providers import ProviderUnavailable, options as provider_options, select_provider


configure_logging()
app = FastAPI(title="SmartBite API", version="1.0.0", lifespan=metrics_lifespan)
app.include_router(account_router)
app.include_router(nutrition_router)
app.include_router(product_input_router)
app.include_router(exclusion_reference_router)
cors_origins = [
    value.strip()
    for value in getenv(
        "SMARTBITE_CORS_ORIGINS",
        "http://localhost:3000,http://localhost:3001",
    ).split(",")
    if value.strip()
]
app.add_middleware(
    CORSMiddleware,
    allow_origins=cors_origins,
    allow_credentials=True,
    allow_methods=["GET", "POST", "PUT", "DELETE"],
    allow_headers=["Authorization", "Content-Type", "X-Request-ID", "Idempotency-Key", "X-Nutrition-Catalog"],
    expose_headers=["X-Request-ID"],
)
app.add_middleware(RequestLoggingMiddleware)


bearer = HTTPBearer(auto_error=False)
generator = configured_recipe_generator()
reviewer = JsonRecipeReviewer(generator.client) if hasattr(generator, "client") else None
generation_runner = GenerationRunner()
USER_WARNING = (
    "Проверка учитывает только названия из ограниченного словаря. "
    "Она не выявляет скрытые компоненты и следы перекрёстного загрязнения "
    "и не является медицинской гарантией."
)


ProviderName = Literal["default", "gemini", "qwen"]


class ProfileUpdate(BaseModel):
    provider: ProviderName = "default"
    preferences: list[str] = Field(default_factory=list, max_length=30)
    exclusions: list[str] = Field(default_factory=list, max_length=30)
    allergies: list[str] = Field(default_factory=list, max_length=30)
    conditions: list[str] = Field(default_factory=list, max_length=30)
    medications: list[str] = Field(default_factory=list, max_length=30)
    use_preferences: bool = True
    learn_from_feedback: bool = True
    collect_statistics: bool = Field(default=True, deprecated=True,
        description="Устаревший параметр: не влияет на общие технические счётчики.")
    save_history: bool = True
    ai_review_enabled: bool = False
    share_health_context: bool = False


class ProfileResponse(ProfileUpdate):
    collect_statistics: bool = Field(default=True, exclude=True)
    email: str


class DifficultySelection(BaseModel):
    difficulty_min: Annotated[int, Field(strict=True, ge=1, le=5)] | None = None
    difficulty_max: Annotated[int, Field(strict=True, ge=1, le=5)] | None = None

    @model_validator(mode="after")
    def consistent_difficulty(self):
        requested_difficulty_range(getattr(self, "difficulty", None), self.difficulty_min, self.difficulty_max)
        return self


class ProductSelection(BaseModel):
    products: list[Annotated[str, Field(min_length=1, max_length=100)]] = Field(default_factory=list, max_length=40)
    products_text: str | None = Field(default=None, max_length=4000)

    @model_validator(mode="after")
    def consistent_product_source(self):
        self.products_text = self.products_text.strip() or None if self.products_text is not None else None
        if self.products_text and self.products:
            raise ValueError("Укажите продукты списком или свободным текстом, а не двумя способами одновременно.")
        return self


class PackPrice(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str = Field(min_length=1, max_length=60)
    size: int = Field(strict=True, ge=1, le=100_000)
    unit: Literal["г", "мл", "шт"]
    price_kopecks: int = Field(strict=True, ge=1, le=100_000_000)


class PurchaseBudget(BaseModel):
    model_config = ConfigDict(extra="forbid")
    max_kopecks: int = Field(strict=True, ge=1, le=100_000_000)
    offers: list[PackPrice] = Field(min_length=1, max_length=12)

    def as_budget(self) -> Budget:
        return Budget(self.max_kopecks, tuple(Offer(**p.model_dump()) for p in self.offers))


class GenerateRequest(DifficultySelection, ProductSelection):
    purchase_budget: PurchaseBudget | None = None
    use_first: list[Annotated[str, Field(min_length=1, max_length=100)]] = Field(default_factory=list, max_length=5)
    max_minutes: int | None = Field(default=None, ge=1, le=1440, strict=True)
    mode: Literal["from_products", "preferences"]
    description: str | None = Field(default=None, max_length=1000)
    preferences: list[Annotated[str, Field(min_length=1, max_length=100)]] = Field(default_factory=list, max_length=30)
    exclusions: list[Annotated[str, Field(min_length=1, max_length=100)]] = Field(default_factory=list, max_length=30)
    difficulty: int | None = Field(default=None, ge=1, le=5)
    equipment: list[Annotated[str, Field(min_length=1, max_length=80)]] = Field(default_factory=list, max_length=12)
    request_context: str | None = Field(default=None, max_length=1000)
    provider: ProviderName | None = None
    ai_review_enabled: bool | None = None


class MvpGenerateRequest(DifficultySelection, ProductSelection):
    purchase_budget: PurchaseBudget | None = None
    use_first: list[Annotated[str, Field(min_length=1, max_length=100)]] = Field(default_factory=list, max_length=5)
    max_minutes: int | None = Field(default=None, ge=1, le=1440, strict=True)
    provider: ProviderName = "default"
    model_config = ConfigDict(extra="forbid")

    mode: Literal["from_products", "preferences"] = "from_products"
    exclusions: list[Annotated[str, Field(min_length=1, max_length=100)]] = Field(default_factory=list, max_length=30)
    preferences: list[Annotated[str, Field(min_length=1, max_length=100)]] = Field(default_factory=list, max_length=30)
    description: str | None = Field(default=None, max_length=1000)
    difficulty: int | None = Field(default=None, ge=1, le=5)
    equipment: list[Annotated[str, Field(min_length=1, max_length=80)]] = Field(default_factory=list, max_length=12)
    request_context: str | None = Field(default=None, max_length=1000)
    ai_review_enabled: bool = False


class PresentationMvpRequest(ProductSelection):
    """Узкий HTTP-контракт демонстрационного сценария MVP."""

    model_config = ConfigDict(extra="forbid")
    exclusions: list[Annotated[str, Field(min_length=1, max_length=100)]] = Field(default_factory=list, max_length=30)
    request_context: str | None = Field(default=None, max_length=1000)


class IngredientResponse(BaseModel):
    name: str
    quantity: str | None


class StepResponse(BaseModel):
    instruction: str
    duration_minutes: int | None = None


class MvpRecipeResponse(BaseModel):
    purchase_kopecks: int | None = None
    input_products: list[str] = Field(default_factory=list)
    difficulty_min: int | None = None
    difficulty_max: int | None = None
    presentation_receipt: str | None = None
    mode: Literal["from_products", "preferences"]
    title: str
    ingredients: list[IngredientResponse]
    preparation_time_minutes: int | None = None
    steps: list[StepResponse]
    missing_products: list[str] = Field(default_factory=list)
    difficulty: int | None = None
    estimated_difficulty: int | None = None
    equipment: list[str] = Field(default_factory=list)
    request_context: str | None = None
    warning: str
    generator: Literal["demo", "ai"]
    provider: ProviderName = "default"
    review_status: Literal["not_requested", "passed"] = "not_requested"


class RatingRequest(BaseModel):
    suitable: bool | None = None
    liked: bool | None = None
    review: str | None = Field(default=None, max_length=1000)
    taste_score: Annotated[int, Field(strict=True, ge=1, le=5)] | None = None
    clarity_score: Annotated[int, Field(strict=True, ge=1, le=5)] | None = None


class DifficultyUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    personal_difficulty: Annotated[int, Field(strict=True, ge=1, le=5)] | None


class RefineRecipeRequest(DifficultySelection):
    scope: Literal["clarify", "adjust", "replace"]
    instruction: str = Field(min_length=1, max_length=1000)
    difficulty: int | None = Field(default=None, ge=1, le=5)
    equipment: list[Annotated[str, Field(min_length=1, max_length=80)]] = Field(default_factory=list, max_length=12)
    request_context: str | None = Field(default=None, max_length=1000)
    provider: ProviderName | None = None
    ai_review_enabled: bool | None = None


class RefinementIngredient(BaseModel):
    name: str = Field(min_length=1, max_length=100)
    quantity: str | None = Field(default=None, max_length=40)


class RefinementStep(BaseModel):
    instruction: str = Field(min_length=1, max_length=500)
    duration_minutes: int | None = Field(default=None, ge=1, le=1440)


class RefinementSource(BaseModel):
    estimated_difficulty: Annotated[int, Field(strict=True, ge=1, le=5)] | None = None
    title: str = Field(min_length=1, max_length=200)
    ingredients: list[RefinementIngredient] = Field(min_length=1, max_length=40)
    steps: list[RefinementStep] = Field(min_length=1, max_length=12)
    preparation_time_minutes: int | None = Field(default=None, ge=1, le=1440)
    missing_products: list[Annotated[str, Field(min_length=1, max_length=100)]] = Field(default_factory=list, max_length=40)

    def to_draft(self) -> RecipeDraft:
        return RecipeDraft(
            title=self.title,
            ingredients=[RecipeIngredient(item.name, item.quantity) for item in self.ingredients],
            steps=[RecipeStep(item.instruction, item.duration_minutes) for item in self.steps],
            preparation_time_minutes=self.preparation_time_minutes,
            missing_products=self.missing_products,
            estimated_difficulty=self.estimated_difficulty,
        )


class AnonymousRefineRequest(BaseModel):
    scope: Literal["clarify", "adjust", "replace"]
    instruction: str = Field(min_length=1, max_length=1000)
    source: MvpGenerateRequest
    recipe: RefinementSource


class ShareResponse(BaseModel):
    share_url: str


class SharedRecipeResponse(BaseModel):
    estimated_difficulty: int | None = None
    title: str
    ingredients: list[IngredientResponse]
    preparation_time_minutes: int | None
    steps: list[StepResponse]
    missing_products: list[str]
    warning: str


class PopularRecipeStat(BaseModel):
    title: str
    ratings: int
    likes: int
    suitable: int


class AnalyticsResponse(BaseModel):
    data_source: str = 'Новые события, без восстановления из рецептов и отзывов; прежняя сводка устарела.'
    users_total: int
    users_last_30_days: int
    recipes_total: int
    ratings_total: int
    likes_total: int
    suitable_total: int
    popular_recipes: list[PopularRecipeStat]


class RecipeResponse(BaseModel):
    purchase_kopecks: int | None = None
    availability: Literal["available", "blocked", "check_unavailable"] = "available"
    difficulty_min: int | None = None
    difficulty_max: int | None = None
    presentation_receipt: str | None = None
    id: int | None
    mode: Literal["from_products", "preferences"]
    is_saved: bool
    title: str
    ingredients: list[IngredientResponse]
    preparation_time_minutes: int | None
    steps: list[StepResponse]
    missing_products: list[str]
    warning: str
    generator: Literal["demo", "ai"]
    suitable: bool | None = None
    liked: bool | None = None
    review: str | None = None
    difficulty: int | None = None
    estimated_difficulty: int | None = None
    personal_difficulty: int | None = None
    effective_difficulty: int | None = None
    kcal_per_serving: float | None = None
    protein_per_serving: float | None = None
    fat_per_serving: float | None = None
    carbs_per_serving: float | None = None
    nutrition_servings: int | None = None
    equipment: list[str] = Field(default_factory=list)
    request_context: str | None = None
    parent_recipe_id: int | None = None
    input_products: list[str] = Field(default_factory=list)
    description: str | None = None
    request_preferences: list[str] = Field(default_factory=list)
    request_exclusions: list[str] = Field(default_factory=list)
    taste_score: int | None = None
    clarity_score: int | None = None
    created_at: datetime | None = None
    provider: ProviderName = "default"
    review_status: Literal["not_requested", "passed"] = "not_requested"


class RecipePage(BaseModel):
    items: list[RecipeResponse]
    total: int
    page: int
    page_size: int
    pages: int


BookReason = Literal["liked", "high_taste", "preference_match", "similar_to_liked", "variety", "not_recent", "saved"]


class BookRecommendationItem(BaseModel):
    recipe: RecipeResponse
    reasons: list[BookReason]


class BookRecommendationsResponse(BaseModel):
    items: list[BookRecommendationItem]
    personalization_enabled: bool
    considered: int
    candidate_limit: Literal[200] = CANDIDATE_LIMIT


class SaveTransientRequest(BaseModel):
    source: MvpGenerateRequest
    recipe: RefinementSource


def recipe_response(recipe: Recipe, rating: RecipeRating | None = None, *, presentation_receipt=None) -> RecipeResponse:
    return RecipeResponse(
        presentation_receipt=presentation_receipt,
        id=recipe.id,
        mode=recipe.mode,
        is_saved=recipe.is_saved,
        title=recipe.title,
        ingredients=[
            IngredientResponse(**item) if isinstance(item, dict) else IngredientResponse(name=str(item), quantity=None)
            for item in recipe.ingredients
        ],
        preparation_time_minutes=recipe.preparation_time_minutes,
        steps=[_step_response(item) for item in recipe.steps],
        missing_products=recipe.missing_products,
        warning=USER_WARNING,
        generator="demo" if (recipe.provider in (None, "default") and isinstance(generator, DemoRecipeGenerator)) else "ai",
        suitable=rating.suitable if rating else None,
        liked=rating.liked if rating else None,
        review=rating.review if rating else None,
        difficulty=recipe.requested_difficulty,
        difficulty_min=recipe.requested_difficulty_min, difficulty_max=recipe.requested_difficulty_max,
        estimated_difficulty=recipe.estimated_difficulty,
        personal_difficulty=recipe.personal_difficulty,
        effective_difficulty=recipe.personal_difficulty if recipe.personal_difficulty is not None else recipe.estimated_difficulty,
        kcal_per_serving=recipe.nutrition_settings.kcal_per_serving if recipe.nutrition_settings else None,
        protein_per_serving=recipe.nutrition_settings.protein_per_serving if recipe.nutrition_settings else None,
        fat_per_serving=recipe.nutrition_settings.fat_per_serving if recipe.nutrition_settings else None,
        carbs_per_serving=recipe.nutrition_settings.carbs_per_serving if recipe.nutrition_settings else None,
        nutrition_servings=recipe.nutrition_settings.servings if recipe.nutrition_settings else None,
        equipment=recipe.equipment,
        request_context=recipe.request_context,
        parent_recipe_id=recipe.parent_recipe_id,
        input_products=recipe.input_products,
        description=recipe.description,
        request_preferences=recipe.request_preferences,
        request_exclusions=recipe.request_exclusions,
        taste_score=rating.taste_score if rating else None,
        clarity_score=rating.clarity_score if rating else None,
        created_at=recipe.created_at,
        provider=recipe.provider or "default",
        review_status=recipe.review_status or "not_requested",
    )


def _check_saved(recipe: Recipe, user: User | None):
    """Для списка, карточки и ссылки учитываем также название и все шаги."""
    profile = user.profile if user else None
    exclusions = (profile.exclusions + profile.allergies if profile else []) + recipe.request_exclusions
    return check_ingredients(
        [item["name"] if isinstance(item, dict) else item for item in recipe.ingredients], exclusions,
        (recipe.title, *(_step_response(step).instruction for step in recipe.steps)),
    )


def library_recipe_response(recipe: Recipe, rating: RecipeRating | None, user: User) -> RecipeResponse:
    """Повторяет проверку перед выдачей старого содержимого, сохраняя место записи в списке."""
    try:
        check = _check_saved(recipe, user)
        if check.allowed is True:
            return recipe_response(recipe, rating)
        availability = "blocked" if check.allowed is False else "check_unavailable"
    except Exception:
        # Сбой проверки не превращает старую запись в разрешённую; подробности не раскрываются.
        availability = "check_unavailable"
    return RecipeResponse(
        availability=availability, id=recipe.id, mode=recipe.mode, is_saved=recipe.is_saved,
        title="Сохранённый рецепт", ingredients=[], steps=[], missing_products=[],
        preparation_time_minutes=None, warning=USER_WARNING, generator="ai", created_at=recipe.created_at,
    )


def _step_response(value: str | dict | RecipeStep) -> StepResponse:
    if isinstance(value, RecipeStep):
        return StepResponse(instruction=value.instruction, duration_minutes=value.duration_minutes)
    if isinstance(value, str):
        return StepResponse(instruction=value)
    return StepResponse(**value)


async def current_user(
    credentials: HTTPAuthorizationCredentials | None = Depends(bearer),
    db: Session = Depends(get_db),
) -> User:
    if credentials is None:
        raise HTTPException(status_code=401, detail="Войдите в аккаунт.")
    user = resolve_session(db, credentials.credentials)
    if user is None:
        raise HTTPException(status_code=401, detail="Сессия завершилась. Войдите снова.")
    if user.email_verified_at is None:
        raise HTTPException(status_code=403, detail={"code": "EMAIL_NOT_VERIFIED", "message": "Подтвердите адрес электронной почты."})
    return user


async def optional_metrics_user(credentials: HTTPAuthorizationCredentials | None = Depends(bearer),
                                db: Session = Depends(get_db)) -> User | None:
    return resolve_session(db, credentials.credentials) if credentials else None


async def optional_feedback_user(credentials: HTTPAuthorizationCredentials | None = Depends(bearer),
                                 db: Session = Depends(get_db)) -> User | None:
    # Предъявленная сессия проверяется строго; просроченный аккаунт не становится гостем.
    if credentials is None:
        return None
    return await current_user(credentials, db)


app.include_router(create_feedback_router(optional_feedback_user))


async def current_readonly_user(
    credentials: HTTPAuthorizationCredentials | None = Depends(bearer),
    db: Session = Depends(get_db),
) -> User:
    if credentials is None:
        raise HTTPException(status_code=401, detail="Войдите в аккаунт.")
    user = resolve_session(db, credentials.credentials, cleanup_expired=False)
    if user is None:
        raise HTTPException(status_code=401, detail="Сессия завершилась. Войдите снова.")
    if user.email_verified_at is None:
        raise HTTPException(status_code=403, detail={"code": "EMAIL_NOT_VERIFIED", "message": "Подтвердите адрес электронной почты."})
    return user


app.include_router(create_my_feedback_router(current_readonly_user))
app.include_router(create_saved_labels_router(current_readonly_user))


def _feedback_preferences(db: Session, user_id: int, *, include_recent: bool = False) -> list[str]:
    recent = db.execute(
        select(Recipe.id.label("recipe_id"), RecipeRating.liked, RecipeRating.suitable,
               Recipe.title, RecipeRating.taste_score, RecipeRating.clarity_score)
        .join(Recipe, Recipe.id == RecipeRating.recipe_id)
        .where(RecipeRating.user_id == user_id, Recipe.user_id == user_id)
        .order_by(RecipeRating.created_at.desc(), RecipeRating.id.desc())
        .limit(FEEDBACK_LIMIT)
    ).all()
    ingredients = {}
    if recent:
        rows = db.execute(select(RecipeIngredientRow.recipe_id, RecipeIngredientRow.name)
            .join(Recipe, Recipe.id == RecipeIngredientRow.recipe_id)
            .where(Recipe.user_id == user_id, RecipeIngredientRow.recipe_id.in_([row.recipe_id for row in recent]))
            .order_by(RecipeIngredientRow.recipe_id, RecipeIngredientRow.position).limit(FEEDBACK_LIMIT * 30)).all()
        for recipe_id, name in rows:
            ingredients.setdefault(recipe_id, []).append(name)
    titles = []
    if include_recent:
        now = utc_now()
        titles = list(db.scalars(select(Recipe.title).where(
            Recipe.user_id == user_id, Recipe.created_at >= now - timedelta(days=7), Recipe.created_at <= now)
            .order_by(Recipe.created_at.desc(), Recipe.id.desc()).limit(RECENT_LIMIT)).all())
    return feedback_preferences([
        RecipeFeedback(title=row.title, ingredients=tuple(ingredients.get(row.recipe_id, ())),
                       liked=row.liked, suitable=row.suitable, taste_score=row.taste_score,
                       clarity_score=row.clarity_score)
        for row in recent
    ], recent_titles=titles)


@app.get("/api/health")
async def health(response: Response) -> dict[str, str]:
    response.headers["X-SmartBite-Generator"] = "demo" if isinstance(generator, DemoRecipeGenerator) else "ai"
    return {"status": "ok"}


@app.get("/api/admin/operations", response_model=OperationReport)
async def admin_operations(
    period: Literal["today", "7d", "30d", "custom"] = "7d",
    timezone_name: str = Query(default="Europe/Moscow", alias="timezone", max_length=80),
    start: date | None = None, end: date | None = None,
    user: User = Depends(current_user), db: Session = Depends(get_db),
) -> OperationReport:
    admins = {item.strip().casefold() for item in getenv("SMARTBITE_ADMIN_EMAILS", "").split(",") if item.strip()}
    if user.email.casefold() not in admins:
        raise HTTPException(403, detail="Доступ к аналитике закрыт.")
    try:
        return operation_report(db, period, timezone_name, start, end)
    except ValueError as error:
        raise HTTPException(422, detail=str(error)) from error


@app.get("/api/admin/analytics", response_model=AnalyticsResponse, deprecated=True)
async def admin_analytics(
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> AnalyticsResponse:
    admins = {
        item.strip().casefold()
        for item in getenv("SMARTBITE_ADMIN_EMAILS", "").split(",")
        if item.strip()
    }
    if user.email.casefold() not in admins:
        raise HTTPException(status_code=403, detail="Доступ к аналитике закрыт.")

    since = utc_now() - timedelta(days=30)
    eligible = select(User.id)
    users_total = db.scalar(select(func.count(User.id)).where(User.id.in_(eligible))) or 0
    users_recent = db.scalar(select(func.count(User.id)).where(User.id.in_(eligible), User.created_at >= since)) or 0
    events = activity_summary(db, since, utc_now())
    recipes_total = db.scalar(select(func.count(OperationMetric.id)).where(
        OperationMetric.operation != "ai_review",
        OperationMetric.outcome == "success", OperationMetric.occurred_at >= since)) or 0
    return AnalyticsResponse(users_total=users_total, users_last_30_days=users_recent,
        recipes_total=recipes_total, ratings_total=events["rated"], likes_total=events["liked"],
        suitable_total=events["suitable"], popular_recipes=[])


class PresentationAcknowledgement(BaseModel):
    model_config = ConfigDict(extra="forbid")
    receipt: str = Field(pattern=r"^[A-Za-z0-9_-]{43}$")


@app.post("/api/analytics/recipe-presented", status_code=204)
async def recipe_presented(request: PresentationAcknowledgement, db: Session = Depends(get_db),
                           stats_user: User | None = Depends(optional_metrics_user)) -> None:
    acknowledge_presentation(db, stats_user, request.receipt)


def _recipe_request_message(error: RecipeRequestError) -> str:
    if isinstance(error, IngredientMismatch):
        names = error.correction.remove or error.correction.include
        shown = ", ".join(f"«{name}»" for name in names[:3])
        mismatch = "продукт, которого" if len(names) == 1 else "продукты, которых"
        hint = " или уточните свой список продуктов" if error.correction.remove else ""
        return (f"В описании блюда есть {mismatch} нет в списке ингредиентов: {shown}. "
                f"Попробуйте подобрать рецепт ещё раз{hint}.")
    messages = {
        "ingredient_consistency": "В названии или шагах есть продукт, которого нет в списке ингредиентов. Попробуйте подобрать рецепт ещё раз.",
        "inventory_mismatch": "Полученный рецепт требует продуктов, которых нет в вашем списке. Повторите подбор или добавьте продукты, которые готовы использовать.",
        "invalid_quantity": "В полученном рецепте не удалось проверить количество одного из ингредиентов. Попробуйте подобрать рецепт ещё раз.",
        "response_structure": "Рецепт пришёл не полностью или с неверными данными. Попробуйте подобрать рецепт ещё раз.",
        "review_rejected": "Не удалось подтвердить, что рецепт соответствует вашим условиям. Попробуйте уточнить запрос или подобрать рецепт ещё раз.",
    }
    return messages.get(error.reason_code, str(error))


@app.post("/api/v1/recipes/generate", response_model=MvpRecipeResponse)
async def generate_mvp_recipe(request: MvpGenerateRequest, http_request: Request,
                              db: Session = Depends(get_db),
                              stats_user: User | None = Depends(optional_metrics_user)) -> JSONResponse:
    receipt = PresentationReceipt()
    try:
        chosen_generator, chosen_reviewer = _runtime(request.provider)
        command = GenerateRecipeCommand(
            provider=request.provider,
            mode=request.mode,
            products=[item.strip() for item in request.products if item.strip()],
            products_text=request.products_text,
            use_first=tuple(request.use_first), max_minutes=request.max_minutes,
            purchase_budget=request.purchase_budget.as_budget() if request.purchase_budget else None,
            description=request.description.strip() if request.description else None,
            preferences=[item.strip() for item in request.preferences if item.strip()],
            exclusions=[item.strip() for item in request.exclusions if item.strip()],
            difficulty=request.difficulty,
            difficulty_min=request.difficulty_min, difficulty_max=request.difficulty_max,
            equipment=request.equipment,
            request_context=request.request_context,
            ai_review_enabled=request.ai_review_enabled,
        )
        candidate = await measured_run(db, stats_user, generation_runner, generate_recipe_use_case, command, chosen_generator, chosen_reviewer, receipt=receipt, diagnostic_input=request.model_dump(exclude={"purchase_budget"}))
    except GenerationBusy:
        return JSONResponse(
            status_code=503,
            content={
                "code": "GENERATOR_BUSY",
                "message": "Сервис генерации занят. Попробуйте ещё раз чуть позже.",
                "request_id": http_request.state.request_id,
            },
        )
    except GenerationTimedOut:
        return JSONResponse(
            status_code=503,
            content={
                "code": "GENERATOR_TIMEOUT",
                "message": "Генератор не ответил вовремя. Попробуйте ещё раз.",
                "request_id": http_request.state.request_id,
            },
        )
    except RecipeSafetyCheckError:
        return JSONResponse(
            status_code=503,
            content={
                "code": "SAFETY_CHECK_UNAVAILABLE",
                "message": "Не удалось проверить ингредиенты. Рецепт не показан; попробуйте ещё раз.",
                "request_id": http_request.state.request_id,
            },
        )
    except RecipeRequestError as error:
        return JSONResponse(
            status_code=422,
            content={
                "code": "RECIPE_REJECTED",
                "message": _recipe_request_message(error),
                "request_id": http_request.state.request_id,
            },
        )
    except RecipeRefusedError as error:
        return JSONResponse(
            status_code=422,
            content={
                "code": "RECIPE_REFUSED",
                "message": str(error),
                "request_id": http_request.state.request_id,
            },
        )
    except RecipeGenerationError:
        return JSONResponse(
            status_code=503,
            content={
                "code": "GENERATOR_UNAVAILABLE",
                "message": "Сервис генерации временно недоступен. Попробуйте ещё раз чуть позже.",
                "request_id": http_request.state.request_id,
            },
        )
    response = MvpRecipeResponse(
        purchase_kopecks=candidate.purchase_kopecks,
        input_products=candidate.input_products or [],
        presentation_receipt=receipt.value,
        mode=request.mode,
        title=candidate.title,
        ingredients=[IngredientResponse(name=item.name, quantity=item.quantity) for item in candidate.ingredients],
        preparation_time_minutes=candidate.preparation_time_minutes,
        steps=[_step_response(item) for item in candidate.steps],
        missing_products=candidate.missing_products,
        difficulty=candidate.difficulty, difficulty_min=candidate.difficulty_min, difficulty_max=candidate.difficulty_max,
        estimated_difficulty=candidate.estimated_difficulty,
        equipment=candidate.equipment or [],
        request_context=candidate.request_context,
        review_status=candidate.review_status,
        provider=request.provider,
        warning=USER_WARNING,
        generator="demo" if isinstance(chosen_generator, DemoRecipeGenerator) else "ai",
    )
    return JSONResponse(content=response.model_dump(mode="json"))


@app.post("/api/v1/mvp/recipes/generate", response_model=MvpRecipeResponse)
async def generate_presentation_mvp_recipe(
    request: PresentationMvpRequest,
    http_request: Request,
    db: Session = Depends(get_db),
    stats_user: User | None = Depends(optional_metrics_user),
) -> JSONResponse:
    """Обособленный сценарий показа: подбор рецепта только из введённых продуктов."""
    return await generate_mvp_recipe(
        MvpGenerateRequest(products=request.products, products_text=request.products_text, exclusions=request.exclusions, request_context=request.request_context),
        http_request, db, stats_user,
    )


def profile_response(user: User) -> ProfileResponse:
    profile = user.profile
    data = {"provider": profile.provider if profile else "default"}
    for name in ("preferences", "exclusions", "allergies", "conditions", "medications"):
        data[name] = getattr(profile, name) if profile else []
    for name in ("use_preferences", "learn_from_feedback", "save_history"):
        data[name] = bool(getattr(profile, name)) if profile else True
    for name in ("ai_review_enabled", "share_health_context"):
        data[name] = bool(getattr(profile, name)) if profile else False
    return ProfileResponse(email=user.email, **data)


@app.get("/api/profile", response_model=ProfileResponse)
async def get_profile(user: User = Depends(current_user)) -> ProfileResponse:
    return profile_response(user)


@app.put("/api/profile", response_model=ProfileResponse)
async def update_profile(values: ProfileUpdate, user: User = Depends(current_user), db: Session = Depends(get_db)) -> ProfileResponse:
    if values.share_health_context and not _health_context_allowed():
        raise HTTPException(422, detail="Передача сведений о здоровье внешней модели на этом сервере отключена.")
    profile = user.profile
    if profile is None:
        profile = Profile(user_id=user.id)
        user.profile = profile
        db.add(profile)
    db.execute(select(Profile.id).where(Profile.user_id == user.id).with_for_update())
    for name, value in values.model_dump(exclude_unset=True).items():
        if name == "collect_statistics":
            continue
        if isinstance(value, list):
            value = list(dict.fromkeys(item.strip() for item in value if item.strip()))
            if any(len(item) > 100 for item in value):
                raise HTTPException(status_code=422, detail="Каждое значение должно быть короче 100 символов.")
        if name == "provider":
            _runtime(value)
        setattr(profile, name, value)
    db.commit()
    return profile_response(user)


@app.delete("/api/account", status_code=204)
async def delete_account(user: User = Depends(current_user), db: Session = Depends(get_db)) -> None:
    lock_activity_owner(db, user)
    forget_metrics(db, user.id)
    db.delete(user)
    db.commit()


@app.post("/api/recipes/generate", response_model=RecipeResponse)
async def generate_recipe(
    request: GenerateRequest,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> RecipeResponse:
    provider = request.provider or (user.profile.provider if user.profile else "default")
    chosen_generator, chosen_reviewer = _runtime(provider)
    products = [item.strip() for item in request.products if item.strip()]
    description = request.description.strip() if request.description else None
    profile = user.profile
    personal = personal_context(profile, _feedback_preferences(db, user.id, include_recent=bool(profile.save_history)) if profile and profile.learn_from_feedback else [], allow_health_context=_health_context_allowed())
    preferences, exclusions = personal.preferences, personal.exclusions
    receipt = PresentationReceipt()
    try:
        candidate = await measured_run(db, user, generation_runner,
            generate_recipe_use_case,
            GenerateRecipeCommand(
                mode=request.mode,
                products=products,
                products_text=request.products_text,
                use_first=tuple(request.use_first), max_minutes=request.max_minutes,
                purchase_budget=request.purchase_budget.as_budget() if request.purchase_budget else None,
                description=description,
                preferences=preferences + [item.strip() for item in request.preferences if item.strip()],
                exclusions=exclusions + [item.strip() for item in request.exclusions if item.strip()],
                difficulty=request.difficulty,
                difficulty_min=request.difficulty_min, difficulty_max=request.difficulty_max,
                equipment=request.equipment,
                request_context=request.request_context,
                ai_review_enabled=request.ai_review_enabled if request.ai_review_enabled is not None else bool(profile and profile.ai_review_enabled),
                health_context=personal.health_context,
                provider=provider,
            ),
            chosen_generator, chosen_reviewer, receipt=receipt, diagnostic_input=request.model_dump(exclude={"purchase_budget"}),
        )
    except RecipeSafetyCheckError as error:
        raise HTTPException(status_code=503, detail=str(error)) from error
    except RecipeRequestError as error:
        raise HTTPException(status_code=422, detail=_recipe_request_message(error)) from error
    except RecipeRefusedError as error:
        raise HTTPException(status_code=422, detail={"code": "RECIPE_REFUSED", "message": str(error)}) from error
    except RecipeGenerationError as error:
        raise HTTPException(status_code=503, detail="Сервис подбора временно недоступен. Попробуйте ещё раз чуть позже.") from error
    except GenerationBusy as error:
        raise HTTPException(
            status_code=503,
            detail="Сервис генерации занят. Попробуйте ещё раз чуть позже.",
        ) from error
    except GenerationTimedOut as error:
        raise HTTPException(
            status_code=503,
            detail="Генератор не ответил вовремя. Попробуйте ещё раз.",
        ) from error

    products = candidate.input_products if candidate.input_products is not None else products
    recipe = Recipe(
        user_id=user.id,
        mode=request.mode,
        input_products=products,
        description=description,
        request_preferences=[item.strip() for item in request.preferences if item.strip()],
        request_exclusions=[item.strip() for item in request.exclusions if item.strip()],
        title=candidate.title,
        ingredients=[{"name": item.name, "quantity": item.quantity} for item in candidate.ingredients],
        preparation_time_minutes=candidate.preparation_time_minutes,
        steps=[{"instruction": item.instruction, "duration_minutes": item.duration_minutes} for item in candidate.steps],
        missing_products=candidate.missing_products,
        requested_difficulty=candidate.difficulty, requested_difficulty_min=candidate.difficulty_min, requested_difficulty_max=candidate.difficulty_max, estimated_difficulty=candidate.estimated_difficulty,
        equipment=candidate.equipment or [],
        request_context=candidate.request_context,
        review_status=candidate.review_status,
        provider=provider,
    )
    if profile and not profile.save_history:
        recipe.is_saved = False
    else:
        db.add(recipe)
        db.commit()
        db.refresh(recipe)
    response = recipe_response(recipe, presentation_receipt=receipt.value)
    response.purchase_kopecks = candidate.purchase_kopecks
    return response


@app.get("/api/recipes/recommendations", response_model=BookRecommendationsResponse)
def recipe_recommendations(
    response: Response, limit: int = Query(default=3, ge=1, le=6),
    user: User = Depends(current_user), db: Session = Depends(get_db),
) -> BookRecommendationsResponse:
    try:
        selection = select_from_book(db, user, limit=limit)
    except RecipeSafetyCheckError:
        raise HTTPException(503, detail="Не удалось проверить состав сохранённых рецептов. Попробуйте обновить подбор позже.") from None
    response.headers["Cache-Control"] = "no-store"
    return BookRecommendationsResponse(
        items=[BookRecommendationItem(
            recipe=recipe_response(selection.recipes[item.recipe_id], selection.ratings.get(item.recipe_id)),
            reasons=list(item.reasons),
        ) for item in selection.suggestions],
        personalization_enabled=selection.personalization_enabled, considered=selection.considered,
    )


@app.get("/api/recipes/page", response_model=RecipePage)
async def paged_recipes(
    response: Response,
    kind: Literal["history", "saved"] = "history",
    mode: Literal["from_products", "preferences"] | None = None,
    created_from: date | None = Query(default=None),
    created_to: date | None = Query(default=None),
    timezone_name: str = Query(default="Europe/Moscow", alias="timezone", min_length=1, max_length=100),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=12, ge=1, le=50),
    q: str = Query(default="", max_length=100),
    difficulty_min: int | None = Query(default=None, ge=1, le=5),
    difficulty_max: int | None = Query(default=None, ge=1, le=5),
    difficulty_state: Literal["any", "rated", "unknown"] = "any",
    kcal_min: float | None = Query(default=None, ge=0, le=4000000, allow_inf_nan=False),
    kcal_max: float | None = Query(default=None, ge=0, le=4000000, allow_inf_nan=False),
    kcal_state: Literal["any", "complete", "unknown"] = "any",
    protein_min: float | None = Query(default=None, ge=0, le=400000, allow_inf_nan=False),
    protein_max: float | None = Query(default=None, ge=0, le=400000, allow_inf_nan=False),
    fat_min: float | None = Query(default=None, ge=0, le=400000, allow_inf_nan=False),
    fat_max: float | None = Query(default=None, ge=0, le=400000, allow_inf_nan=False),
    carbs_min: float | None = Query(default=None, ge=0, le=400000, allow_inf_nan=False),
    carbs_max: float | None = Query(default=None, ge=0, le=400000, allow_inf_nan=False),
    time_min: int | None = Query(default=None, ge=1, le=1440),
    time_max: int | None = Query(default=None, ge=1, le=1440),
    sort: Literal["newest", "oldest", "time_asc", "difficulty_asc", "kcal_asc", "protein_desc"] = "newest",
    taste: Literal["any", "high", "medium", "low", "unrated"] = "any",
    user: User = Depends(current_user), db: Session = Depends(get_db),
) -> RecipePage:
    filters = [Recipe.user_id == user.id]
    if kind == "saved":
        filters.append(Recipe.is_saved.is_(True))
    search = q.strip()
    if search:
        pattern = "%" + search.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"
        filters.append(Recipe.title.ilike(pattern, escape="\\") | Recipe.ingredient_rows.any(RecipeIngredientRow.name.ilike(pattern, escape="\\")))
    try:
        filters.extend(library_conditions(difficulty_min=difficulty_min, difficulty_max=difficulty_max,
            difficulty_state=difficulty_state, kcal_min=kcal_min, kcal_max=kcal_max, kcal_state=kcal_state,
            time_min=time_min, time_max=time_max, mode=mode, created_from=created_from,
            created_to=created_to, timezone_name=timezone_name, taste=taste, rating_user_id=user.id,
            protein_min=protein_min, protein_max=protein_max, fat_min=fat_min, fat_max=fat_max,
            carbs_min=carbs_min, carbs_max=carbs_max))
    except ValueError as error:
        raise HTTPException(422, detail=str(error)) from error
    total = db.scalar(select(func.count(Recipe.id)).where(*filters)) or 0
    query = select(Recipe).where(*filters).order_by(*library_order(sort))
    query = query.options(*(selectinload(getattr(Recipe, name)) for name in (
        "rating", "input_product_rows", "ingredient_rows", "step_rows", "missing_product_rows", "equipment_rows", "request_settings", "nutrition_settings")))
    records = db.scalars(query.offset((page - 1) * page_size).limit(page_size)).all()
    response.headers["Cache-Control"] = "no-store"
    return RecipePage(items=[library_recipe_response(record, record.rating, user) for record in records],
                      total=total, page=page, page_size=page_size, pages=max(1, (total + page_size - 1) // page_size))


def _import_key(key, payload, *, required=False):
    try:
        return import_identity(key, payload, required=required)
    except ValueError as error:
        raise HTTPException(422, detail=str(error)) from error


def _import_command(request, profile, *, ai_review=True):
    source = request.source
    personal = personal_context(profile, [], allow_health_context=_health_context_allowed())
    return GenerateRecipeCommand(
        mode=source.mode, products=source.products, description=source.description,
        preferences=personal.preferences + source.preferences, exclusions=personal.exclusions + source.exclusions,
        difficulty=source.difficulty, difficulty_min=source.difficulty_min, difficulty_max=source.difficulty_max,
        equipment=source.equipment, request_context=source.request_context,
        ai_review_enabled=ai_review and (source.ai_review_enabled or bool(profile and profile.ai_review_enabled)),
        health_context=personal.health_context, provider=source.provider)


def _supplied_recipe(request):
    class SuppliedGenerator:
        def generate(self, *_args):
            return request.recipe.to_draft()
    return SuppliedGenerator()


def _recheck_import(request, profile):
    """Повторяет все локальные проверки с текущим профилем, без модели под lock."""
    try:
        return generate_recipe_use_case(_import_command(request, profile, ai_review=False), _supplied_recipe(request))
    except RecipeSafetyCheckError as error:
        raise HTTPException(503, detail=str(error)) from error
    except RecipeRequestError as error:
        raise HTTPException(422, detail=str(error)) from error


def _replayed_import(db, user, identity):
    try:
        record = imported_recipe(db, user.id, identity)
    except ImportOperationError as error:
        raise HTTPException(409, detail={"code": error.code, "message": str(error)}) from error
    if record is None:
        return None
    # Повтор не создаёт события, но применяет актуальные ограничения владельца.
    request = SaveTransientRequest(source=MvpGenerateRequest(
        mode=record.mode, products=record.input_products, description=record.description,
        exclusions=record.request_exclusions, preferences=record.request_preferences,
        equipment=record.equipment, request_context=record.request_context,
        difficulty=record.requested_difficulty, difficulty_min=record.requested_difficulty_min,
        difficulty_max=record.requested_difficulty_max, provider=record.provider or "default"),
        recipe=RefinementSource(title=record.title,
            ingredients=record.ingredients,
            steps=record.steps,
            preparation_time_minutes=record.preparation_time_minutes, estimated_difficulty=record.estimated_difficulty))
    _recheck_import(request, user.profile)
    return recipe_response(record, record.rating)


def _lock_import_owner(db, user):
    """Один порядок Profile → User; внешние проверки завершены до блокировки."""
    lock_activity_owner(db, user)
    profile = db.scalar(select(Profile).where(Profile.user_id == user.id)
        .options(selectinload(Profile.settings)).with_for_update().execution_options(populate_existing=True))
    owner_query = select(User.id).where(User.id == user.id)
    owner_query = owner_query.with_for_update(read=True, key_share=True) if profile else owner_query.with_for_update()
    if db.scalar(owner_query) is None:
        raise HTTPException(401, detail="Аккаунт удалён. Войдите снова.")
    return profile


async def _validate_import(request, profile):
    _, chosen_reviewer = _runtime(request.source.provider)
    try:
        return await generation_runner.run(generate_recipe_use_case, _import_command(request, profile),
            _supplied_recipe(request), chosen_reviewer)
    except RecipeSafetyCheckError as error:
        raise HTTPException(503, detail=str(error)) from error
    except RecipeRequestError as error:
        raise HTTPException(422, detail=str(error)) from error
    except (GenerationBusy, GenerationTimedOut) as error:
        raise HTTPException(503, detail="Проверка занята. Попробуйте позже.") from error


def _store_import(db, user, request, candidate, identity, *, shared=False):
    source = request.source
    record = Recipe(user_id=user.id, mode=source.mode, is_saved=True,
        input_products=source.products, description=source.description,
        request_preferences=source.preferences, request_exclusions=source.exclusions,
        title=candidate.title, ingredients=[dict(name=item.name, quantity=item.quantity) for item in candidate.ingredients],
        steps=[dict(instruction=item.instruction, duration_minutes=item.duration_minutes) for item in candidate.steps],
        preparation_time_minutes=candidate.preparation_time_minutes,
        missing_products=[item.name for item in candidate.ingredients] if shared else candidate.missing_products,
        requested_difficulty=candidate.difficulty, requested_difficulty_min=candidate.difficulty_min,
        requested_difficulty_max=candidate.difficulty_max, estimated_difficulty=candidate.estimated_difficulty,
        equipment=candidate.equipment or [], request_context=candidate.request_context,
        review_status=candidate.review_status, provider=source.provider)
    db.add(record)
    if shared:
        # Пока удерживается ссылка чужого автора, не берём глобальные cleanup-locks.
        add_activity(db, user, record, "saved", cleanup=False)
    else:
        add_activity(db, user, record, "saved")
    remember_import(db, user.id, identity, record)
    # Ответ строится под блокировкой; после commit аккаунт уже может быть удалён.
    response = recipe_response(record)
    db.commit()
    return response


@app.post("/api/recipes/import", response_model=RecipeResponse, status_code=201)
async def save_transient_recipe(request: SaveTransientRequest, user: User = Depends(current_user),
                                db: Session = Depends(get_db),
                                idempotency_key: Annotated[str | None, Header(alias="Idempotency-Key")] = None) -> RecipeResponse:
    identity = _import_key(idempotency_key, {"kind": "transient", "payload": request.model_dump(mode="json")})
    replay = _replayed_import(db, user, identity)
    if replay is not None:
        return replay
    candidate = await _validate_import(request, user.profile)
    profile = _lock_import_owner(db, user)
    replay = _replayed_import(db, user, identity)
    if replay is not None:
        return replay
    _recheck_import(request, profile)
    return _store_import(db, user, request, candidate, identity)


class SharedImportRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")


@app.post("/api/shared/recipes/{share_token}/import", response_model=RecipeResponse, status_code=201)
async def import_shared_recipe(share_token: str, request: SharedImportRequest, user: User = Depends(current_user),
                                db: Session = Depends(get_db),
                                idempotency_key: Annotated[str | None, Header(alias="Idempotency-Key")] = None) -> RecipeResponse:
    identity = _import_key(idempotency_key, {"kind": "shared", "share_token": share_token}, required=True)
    replay = _replayed_import(db, user, identity)
    if replay is not None:
        return replay
    public = await read_shared_recipe(share_token, db)
    copy_request = SaveTransientRequest(
        source=MvpGenerateRequest(mode="preferences", products=[], description="Сохранённый рецепт по общей ссылке"),
        recipe=RefinementSource(title=public.title, ingredients=[item.model_dump() for item in public.ingredients],
            steps=[item.model_dump() for item in public.steps],
            preparation_time_minutes=public.preparation_time_minutes, estimated_difficulty=public.estimated_difficulty))
    candidate = await _validate_import(copy_request, user.profile)
    profile = _lock_import_owner(db, user)
    replay = _replayed_import(db, user, identity)
    if replay is not None:
        return replay
    # Отзыв ссылки/удаление автора не могут вклиниться между этим чтением и commit.
    original = db.scalar(select(Recipe).where(Recipe.share_token == share_token)
        .options(selectinload(Recipe.user).selectinload(User.profile).selectinload(Profile.settings),
                 selectinload(Recipe.request_settings))
        .with_for_update(read=True, of=Recipe).execution_options(populate_existing=True))
    if original is None:
        raise HTTPException(404, detail="Ссылка недействительна или отозвана.")
    latest = await read_shared_recipe(share_token, db)
    if latest != public:
        raise HTTPException(409, detail={"code": "SHARED_RECIPE_CHANGED", "message": "Рецепт изменился. Откройте ссылку заново."})
    _recheck_import(copy_request, profile)
    return _store_import(db, user, copy_request, candidate, identity, shared=True)


@app.get("/api/recipes", response_model=list[RecipeResponse])
async def list_recipes(response: Response, user: User = Depends(current_user), db: Session = Depends(get_db)) -> list[RecipeResponse]:
    records = db.scalars(
        select(Recipe).where(Recipe.user_id == user.id, Recipe.is_saved.is_(True)).order_by(Recipe.created_at.desc())
    ).all()
    response.headers["Cache-Control"] = "no-store"
    return [library_recipe_response(record, record.rating, user) for record in records]


@app.get("/api/recipes/history", response_model=list[RecipeResponse])
async def recipe_history(response: Response, user: User = Depends(current_user), db: Session = Depends(get_db)) -> list[RecipeResponse]:
    records = db.scalars(
        select(Recipe).where(Recipe.user_id == user.id).order_by(Recipe.created_at.desc())
    ).all()
    response.headers["Cache-Control"] = "no-store"
    return [library_recipe_response(record, record.rating, user) for record in records]


async def _run_refinement(command: RefineRecipeCommand, db: Session, user: User | None = None, *, receipt=None, diagnostic_input=None):
    chosen_generator, chosen_reviewer = _runtime(command.request.provider)
    try:
        return await measured_run(db, user, generation_runner, refine_recipe_use_case, command, chosen_generator, chosen_reviewer, receipt=receipt, diagnostic_input=diagnostic_input)
    except RecipeSafetyCheckError as error:
        raise HTTPException(status_code=503, detail=str(error)) from error
    except RecipeRequestError as error:
        raise HTTPException(status_code=422, detail=_recipe_request_message(error)) from error
    except RecipeRefusedError as error:
        raise HTTPException(status_code=422, detail={"code": "RECIPE_REFUSED", "message": str(error)}) from error
    except RecipeGenerationError as error:
        raise HTTPException(status_code=503, detail="Сервис доработки временно недоступен. Попробуйте ещё раз чуть позже.") from error
    except GenerationBusy as error:
        raise HTTPException(status_code=503, detail="Сервис генерации занят. Попробуйте позже.") from error
    except GenerationTimedOut as error:
        raise HTTPException(status_code=503, detail="Генератор не ответил вовремя. Попробуйте позже.") from error


@app.post("/api/v1/recipes/refine", response_model=MvpRecipeResponse, responses={503: {"description": "Генератор или проверка временно недоступны"}})
async def refine_anonymous_recipe(request: AnonymousRefineRequest, db: Session = Depends(get_db),
                                  stats_user: User | None = Depends(optional_metrics_user)) -> MvpRecipeResponse:
    source = request.source
    receipt = PresentationReceipt()
    candidate = await _run_refinement(RefineRecipeCommand(
        source=request.recipe.to_draft(),
        request=GenerateRecipeCommand(**source.model_dump()),
        scope=request.scope,
        instruction=request.instruction,
    ), db, stats_user, receipt=receipt, diagnostic_input={**source.model_dump(), "instruction": request.instruction})
    return MvpRecipeResponse(
        input_products=candidate.input_products or [],
        presentation_receipt=receipt.value,
        mode=source.mode, title=candidate.title,
        ingredients=[IngredientResponse(name=item.name, quantity=item.quantity) for item in candidate.ingredients],
        preparation_time_minutes=candidate.preparation_time_minutes,
        steps=[_step_response(item) for item in candidate.steps],
        missing_products=candidate.missing_products,
        difficulty=candidate.difficulty, difficulty_min=candidate.difficulty_min, difficulty_max=candidate.difficulty_max, estimated_difficulty=candidate.estimated_difficulty, equipment=candidate.equipment or [],
        request_context=candidate.request_context, provider=source.provider, review_status=candidate.review_status, warning=USER_WARNING,
        generator="demo" if (source.provider == "default" and isinstance(generator, DemoRecipeGenerator)) else "ai",
    )


@app.post("/api/recipes/refine-transient", response_model=MvpRecipeResponse)
async def refine_transient_recipe(request: AnonymousRefineRequest, user: User = Depends(current_user), db: Session = Depends(get_db)) -> MvpRecipeResponse:
    source = request.source
    profile = user.profile
    personal = personal_context(profile, _feedback_preferences(db, user.id) if profile and profile.learn_from_feedback else [], allow_health_context=_health_context_allowed())
    receipt = PresentationReceipt()
    candidate = await _run_refinement(RefineRecipeCommand(
        source=request.recipe.to_draft(),
        request=GenerateRecipeCommand(mode=source.mode, products=source.products, products_text=source.products_text, description=source.description,
            preferences=personal.preferences + source.preferences, exclusions=personal.exclusions + source.exclusions,
            difficulty=source.difficulty, difficulty_min=source.difficulty_min, difficulty_max=source.difficulty_max, equipment=source.equipment, request_context=source.request_context,
            ai_review_enabled=source.ai_review_enabled or bool(profile and profile.ai_review_enabled), health_context=personal.health_context, provider=source.provider),
        scope=request.scope, instruction=request.instruction), db, user, receipt=receipt, diagnostic_input={**source.model_dump(), "instruction": request.instruction})
    return MvpRecipeResponse(input_products=candidate.input_products or [], presentation_receipt=receipt.value, mode=source.mode, title=candidate.title,
        ingredients=[IngredientResponse(name=item.name, quantity=item.quantity) for item in candidate.ingredients],
        steps=[_step_response(item) for item in candidate.steps], preparation_time_minutes=candidate.preparation_time_minutes,
        missing_products=candidate.missing_products, difficulty=candidate.difficulty, difficulty_min=candidate.difficulty_min, difficulty_max=candidate.difficulty_max, estimated_difficulty=candidate.estimated_difficulty, equipment=candidate.equipment or [],
        request_context=candidate.request_context, provider=source.provider, warning=USER_WARNING, review_status=candidate.review_status,
        generator="demo" if (source.provider == "default" and isinstance(generator, DemoRecipeGenerator)) else "ai")


@app.post("/api/recipes/{recipe_id}/refine", response_model=RecipeResponse, responses={404: {"description": "Рецепт не найден"}, 503: {"description": "Генератор или проверка временно недоступны"}})
async def refine_recipe(
    recipe_id: int,
    request: RefineRecipeRequest,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> RecipeResponse:
    source = db.scalar(select(Recipe).where(Recipe.id == recipe_id, Recipe.user_id == user.id))
    if source is None:
        raise HTTPException(status_code=404, detail="Рецепт не найден.")
    profile = user.profile
    personal = personal_context(profile, _feedback_preferences(db, user.id) if profile and profile.learn_from_feedback else [], allow_health_context=_health_context_allowed())
    command = GenerateRecipeCommand(
        mode=source.mode,
        products=source.input_products,
        description=source.description,
        preferences=personal.preferences + source.request_preferences,
        exclusions=personal.exclusions + source.request_exclusions,
        difficulty=request.difficulty if "difficulty" in request.model_fields_set else (
            None if {"difficulty_min", "difficulty_max"} & request.model_fields_set else source.requested_difficulty),
        difficulty_min=request.difficulty_min if {"difficulty", "difficulty_min", "difficulty_max"} & request.model_fields_set else source.requested_difficulty_min,
        difficulty_max=request.difficulty_max if {"difficulty", "difficulty_min", "difficulty_max"} & request.model_fields_set else source.requested_difficulty_max,
        equipment=request.equipment if "equipment" in request.model_fields_set else source.equipment,
        request_context=request.request_context if "request_context" in request.model_fields_set else source.request_context,
        ai_review_enabled=request.ai_review_enabled if request.ai_review_enabled is not None else bool(profile and profile.ai_review_enabled),
        health_context=personal.health_context,
        provider=request.provider or source.provider,
    )
    receipt = PresentationReceipt()
    candidate = await _run_refinement(RefineRecipeCommand(
        source=RecipeDraft(
            title=source.title,
            ingredients=[RecipeIngredient(**item) for item in source.ingredients],
            steps=[RecipeStep(**item) for item in source.steps],
            preparation_time_minutes=source.preparation_time_minutes,
            missing_products=source.missing_products,
        ),
        request=command, scope=request.scope, instruction=request.instruction,
    ), db, user, receipt=receipt, diagnostic_input=request.model_dump(exclude_unset=True))
    refined = Recipe(
        user_id=user.id, parent_recipe_id=source.id, mode=source.mode,
        input_products=source.input_products, description=source.description,
        request_preferences=source.request_preferences, request_exclusions=source.request_exclusions,
        title=candidate.title,
        ingredients=[{"name": item.name, "quantity": item.quantity} for item in candidate.ingredients],
        preparation_time_minutes=candidate.preparation_time_minutes,
        steps=[{"instruction": item.instruction, "duration_minutes": item.duration_minutes} for item in candidate.steps],
        missing_products=candidate.missing_products,
        requested_difficulty=candidate.difficulty, requested_difficulty_min=candidate.difficulty_min, requested_difficulty_max=candidate.difficulty_max, estimated_difficulty=candidate.estimated_difficulty,
        equipment=candidate.equipment or [], request_context=candidate.request_context,
        review_status=candidate.review_status,
        provider=command.provider,
    )
    if profile and not profile.save_history:
        refined.is_saved = False
        return recipe_response(refined, presentation_receipt=receipt.value)
    db.add(refined)
    db.commit()
    db.refresh(refined)
    return recipe_response(refined, presentation_receipt=receipt.value)


@app.post("/api/recipes/{recipe_id}/share", response_model=ShareResponse)
async def share_recipe(
    recipe_id: int,
    request: Request,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> ShareResponse:
    lock_activity_owner(db, user)
    record = db.scalar(select(Recipe).where(Recipe.id == recipe_id, Recipe.user_id == user.id).with_for_update().execution_options(populate_existing=True))
    if record is None:
        raise HTTPException(status_code=404, detail="Рецепт не найден.")
    if _check_saved(record, user).allowed is not True:
        raise HTTPException(status_code=422, detail="Рецепт не прошёл повторную проверку и не опубликован.")
    if record.share_token is None:
        record.share_token = secrets.token_urlsafe(24)
        add_activity(db, user, record, "share_created")
        db.commit()
    return ShareResponse(
        share_url=f"{str(request.base_url).rstrip('/')}/api/shared/recipes/{record.share_token}"
    )


@app.delete("/api/recipes/{recipe_id}/share", status_code=204)
async def revoke_recipe_share(
    recipe_id: int,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> None:
    lock_activity_owner(db, user)
    record = db.scalar(select(Recipe).where(Recipe.id == recipe_id, Recipe.user_id == user.id).with_for_update().execution_options(populate_existing=True))
    if record is None:
        raise HTTPException(status_code=404, detail="Рецепт не найден.")
    record.share_token = None
    db.commit()


@app.get("/api/shared/recipes/{share_token}", response_model=SharedRecipeResponse)
async def read_shared_recipe(share_token: str, db: Session = Depends(get_db)) -> SharedRecipeResponse:
    record = db.scalar(select(Recipe).where(Recipe.share_token == share_token))
    if record is None:
        raise HTTPException(status_code=404, detail="Ссылка недействительна или отозвана.")
    if _check_saved(record, record.user).allowed is not True:
        raise HTTPException(status_code=404, detail="Рецепт больше недоступен по этой ссылке.")
    return SharedRecipeResponse(
        title=record.title,
        estimated_difficulty=record.estimated_difficulty,
        ingredients=[IngredientResponse(**item) for item in record.ingredients],
        preparation_time_minutes=record.preparation_time_minutes,
        steps=[_step_response(item) for item in record.steps],
        missing_products=record.missing_products,
        warning=USER_WARNING,
    )


@app.put("/api/recipes/{recipe_id}/save", response_model=RecipeResponse)
async def save_recipe(
    recipe_id: int,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> RecipeResponse:
    lock_activity_owner(db, user)
    record = db.scalar(select(Recipe).where(Recipe.id == recipe_id, Recipe.user_id == user.id).with_for_update().execution_options(populate_existing=True))
    if record is None:
        raise HTTPException(status_code=404, detail="Рецепт не найден.")
    if _check_saved(record, user).allowed is not True:
        raise HTTPException(status_code=422, detail="Рецепт не прошёл повторную проверку и не сохранён.")
    changed = not record.is_saved
    record.is_saved = True
    if changed:
        add_activity(db, user, record, "saved")
    db.commit()
    db.refresh(record)
    return recipe_response(record, record.rating)


@app.put("/api/recipes/{recipe_id}/difficulty", response_model=RecipeResponse)
async def update_recipe_difficulty(recipe_id: int, request: DifficultyUpdate,
                                   user: User = Depends(current_user), db: Session = Depends(get_db)) -> RecipeResponse:
    record = db.scalar(select(Recipe).where(Recipe.id == recipe_id, Recipe.user_id == user.id))
    if record is None:
        raise HTTPException(404, detail="Рецепт не найден.")
    if _check_saved(record, user).allowed is not True:
        raise HTTPException(422, detail="Сохранённый рецепт не прошёл повторную проверку.")
    record.personal_difficulty = request.personal_difficulty
    db.commit()
    return recipe_response(record, record.rating)


@app.get("/api/recipes/{recipe_id}/nutrition", response_model=SavedNutrition)
async def get_recipe_nutrition(recipe_id: int, user: User = Depends(current_user), db: Session = Depends(get_db),
                               nutrition_catalog: Literal["russian", "reference"] = Header(default="reference", alias="X-Nutrition-Catalog")) -> SavedNutrition:
    record = db.scalar(select(Recipe).where(Recipe.id == recipe_id, Recipe.user_id == user.id))
    if record is None:
        raise HTTPException(404, detail="Рецепт не найден.")
    return read_settings(record, prefer_russian=nutrition_catalog == "russian")


@app.put("/api/recipes/{recipe_id}/nutrition", response_model=SavedNutrition)
async def save_recipe_nutrition(recipe_id: int, request: EstimateRequest,
                                user: User = Depends(current_user), db: Session = Depends(get_db),
                                nutrition_catalog: Literal["russian", "reference"] = Header(default="reference", alias="X-Nutrition-Catalog")) -> SavedNutrition:
    record = db.scalar(select(Recipe).where(Recipe.id == recipe_id, Recipe.user_id == user.id))
    if record is None:
        raise HTTPException(404, detail="Рецепт не найден.")
    try:
        return save_settings(db, record, request, prefer_russian=nutrition_catalog == "russian")
    except NutritionUnavailable as error:
        raise HTTPException(503, detail=str(error)) from error
    except ValueError as error:
        raise HTTPException(422, detail=str(error)) from error


@app.get("/api/recipes/{recipe_id}", response_model=RecipeResponse)
async def get_recipe(
    recipe_id: int,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> RecipeResponse:
    record = db.scalar(select(Recipe).where(Recipe.id == recipe_id, Recipe.user_id == user.id))
    if record is None:
        raise HTTPException(status_code=404, detail="Рецепт не найден.")
    if _check_saved(record, user).allowed is not True:
        raise HTTPException(status_code=422, detail="Сохранённый рецепт не прошёл повторную проверку.")
    return recipe_response(record, record.rating)


@app.delete("/api/recipes/{recipe_id}", status_code=204)
async def delete_recipe(
    recipe_id: int,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> None:
    record = db.scalar(select(Recipe).where(Recipe.id == recipe_id, Recipe.user_id == user.id))
    if record is None:
        raise HTTPException(status_code=404, detail="Рецепт не найден.")
    db.delete(record)
    db.commit()


@app.put("/api/recipes/{recipe_id}/rating", response_model=RecipeResponse)
async def rate_recipe(
    recipe_id: int,
    rating: RatingRequest,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> RecipeResponse:
    lock_activity_owner(db, user)
    record = db.scalar(select(Recipe).where(Recipe.id == recipe_id, Recipe.user_id == user.id).with_for_update().execution_options(populate_existing=True))
    if record is None:
        raise HTTPException(status_code=404, detail="Рецепт не найден.")
    provided_feedback = rating.model_dump(exclude_unset=True)
    if not provided_feedback or all(
        value is None or (key == "review" and not value.strip())
        for key, value in provided_feedback.items()
    ):
        raise HTTPException(status_code=422, detail="Укажите оценку, соответствие рецепта или отзыв.")
    changed_values = {name: value for name, value in provided_feedback.items() if name in RATING_FIELDS
                      and ((record.rating is None and value is not None) or (record.rating is not None and value != getattr(record.rating, name)))}
    if record.rating is None:
        db.add(RecipeRating(
            user_id=user.id,
            recipe_id=record.id,
            suitable=rating.suitable,
            liked=rating.liked,
            review=rating.review.strip() if rating.review else None,
            taste_score=rating.taste_score, clarity_score=rating.clarity_score,
        ))
    else:
        if "suitable" in provided_feedback:
            record.rating.suitable = rating.suitable
        if "liked" in provided_feedback:
            record.rating.liked = rating.liked
        if "review" in provided_feedback:
            record.rating.review = rating.review.strip() if rating.review else None
        for name in ("taste_score", "clarity_score"):
            if name in provided_feedback:
                setattr(record.rating, name, getattr(rating, name))
        record.rating.created_at = utc_now()
    if changed_values:
        add_activity(db, user, record, "rated", changed_values)
    db.commit()
    db.refresh(record)
    return library_recipe_response(record, record.rating, user)


@app.delete("/api/recipes/{recipe_id}/save", response_model=RecipeResponse)
async def unsave_recipe(recipe_id: int, user: User = Depends(current_user), db: Session = Depends(get_db)) -> RecipeResponse:
    lock_activity_owner(db, user)
    record = db.scalar(select(Recipe).where(Recipe.id == recipe_id, Recipe.user_id == user.id).with_for_update().execution_options(populate_existing=True))
    if record is None:
        raise HTTPException(404, detail="Рецепт не найден.")
    record.is_saved = False
    db.commit()
    return library_recipe_response(record, record.rating, user)


def _runtime(provider: str):
    try:
        selected = select_provider(provider, generator)
    except ProviderUnavailable as error:
        raise HTTPException(422, detail=str(error)) from error
    return selected, reviewer if provider == "default" else JsonRecipeReviewer(selected.client)


@app.get("/api/generation/options")
def generation_options():
    return provider_options()


@app.get("/api/cooking/options")
def cooking_options():
    return json.loads((Path(__file__).parent / "data/cooking-equipment.json").read_text())


def _health_context_allowed() -> bool:
    return getenv("SMARTBITE_ALLOW_HEALTH_CONTEXT", "false").casefold() == "true"


class GenerationCapabilities(BaseModel):
    health_context_available: bool


@app.get("/api/generation/capabilities", response_model=GenerationCapabilities)
def generation_capabilities():
    return GenerationCapabilities(health_context_available=_health_context_allowed())

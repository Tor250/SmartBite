import secrets
import json
from pathlib import Path
from os import getenv
from typing import Annotated, Literal

from fastapi import Depends, FastAPI, HTTPException, Query, Request, Response
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import BaseModel, ConfigDict, Field
from datetime import datetime, timedelta

from sqlalchemy import case, func, select
from sqlalchemy.orm import Session, selectinload

from .auth_service import resolve_session
from .account_api import router as account_router
from .application.recipes import (
    GenerateRecipeCommand,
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
from .models import Profile, Recipe, RecipeIngredientRow, RecipeRating, UsageEvent, User, utc_now
from .observability import RequestLoggingMiddleware, configure_logging
from .safety import check_ingredients
from .nutrition_api import router as nutrition_router
from .personalization import personal_context
from .recipe_review import JsonRecipeReviewer
from .providers import ProviderUnavailable, options as provider_options, select_provider


configure_logging()
app = FastAPI(title="SmartBite API", version="1.0.0")
app.include_router(account_router)
app.include_router(nutrition_router)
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
    allow_headers=["Authorization", "Content-Type", "X-Request-ID"],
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
    collect_statistics: bool = True
    save_history: bool = True
    ai_review_enabled: bool = False
    share_health_context: bool = False


class ProfileResponse(ProfileUpdate):
    email: str


class GenerateRequest(BaseModel):
    mode: Literal["from_products", "preferences"]
    products: list[Annotated[str, Field(min_length=1, max_length=100)]] = Field(default_factory=list, max_length=40)
    description: str | None = Field(default=None, max_length=1000)
    preferences: list[Annotated[str, Field(min_length=1, max_length=100)]] = Field(default_factory=list, max_length=30)
    exclusions: list[Annotated[str, Field(min_length=1, max_length=100)]] = Field(default_factory=list, max_length=30)
    difficulty: int | None = Field(default=None, ge=1, le=5)
    equipment: list[Annotated[str, Field(min_length=1, max_length=80)]] = Field(default_factory=list, max_length=12)
    request_context: str | None = Field(default=None, max_length=1000)
    provider: ProviderName | None = None
    ai_review_enabled: bool | None = None


class MvpGenerateRequest(BaseModel):
    provider: ProviderName = "default"
    model_config = ConfigDict(extra="forbid")

    mode: Literal["from_products", "preferences"] = "from_products"
    products: list[Annotated[str, Field(min_length=1, max_length=100)]] = Field(default_factory=list, max_length=40)
    exclusions: list[Annotated[str, Field(min_length=1, max_length=100)]] = Field(default_factory=list, max_length=30)
    preferences: list[Annotated[str, Field(min_length=1, max_length=100)]] = Field(default_factory=list, max_length=30)
    description: str | None = Field(default=None, max_length=1000)
    difficulty: int | None = Field(default=None, ge=1, le=5)
    equipment: list[Annotated[str, Field(min_length=1, max_length=80)]] = Field(default_factory=list, max_length=12)
    request_context: str | None = Field(default=None, max_length=1000)
    ai_review_enabled: bool = False


class PresentationMvpRequest(BaseModel):
    """Узкий HTTP-контракт демонстрационного сценария MVP."""

    model_config = ConfigDict(extra="forbid")
    products: list[Annotated[str, Field(min_length=1, max_length=100)]] = Field(min_length=1, max_length=40)
    exclusions: list[Annotated[str, Field(min_length=1, max_length=100)]] = Field(default_factory=list, max_length=30)
    request_context: str | None = Field(default=None, max_length=1000)


class IngredientResponse(BaseModel):
    name: str
    quantity: str | None


class StepResponse(BaseModel):
    instruction: str
    duration_minutes: int | None = None


class MvpRecipeResponse(BaseModel):
    mode: Literal["from_products", "preferences"]
    title: str
    ingredients: list[IngredientResponse]
    preparation_time_minutes: int | None = None
    steps: list[StepResponse]
    missing_products: list[str] = Field(default_factory=list)
    difficulty: int | None = None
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


class RefineRecipeRequest(BaseModel):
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
        )


class AnonymousRefineRequest(BaseModel):
    scope: Literal["clarify", "adjust", "replace"]
    instruction: str = Field(min_length=1, max_length=1000)
    source: MvpGenerateRequest
    recipe: RefinementSource


class ShareResponse(BaseModel):
    share_url: str


class SharedRecipeResponse(BaseModel):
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
    users_total: int
    users_last_30_days: int
    recipes_total: int
    ratings_total: int
    likes_total: int
    suitable_total: int
    popular_recipes: list[PopularRecipeStat]


class RecipeResponse(BaseModel):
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


class SaveTransientRequest(BaseModel):
    source: MvpGenerateRequest
    recipe: RefinementSource


def recipe_response(recipe: Recipe, rating: RecipeRating | None = None) -> RecipeResponse:
    return RecipeResponse(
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


def _feedback_preferences(db: Session, user_id: int) -> list[str]:
    recent = db.execute(
        select(RecipeRating.liked, RecipeRating.suitable, Recipe.title, RecipeRating.taste_score, RecipeRating.clarity_score)
        .join(Recipe, Recipe.id == RecipeRating.recipe_id)
        .where(RecipeRating.user_id == user_id)
        .order_by(RecipeRating.created_at.desc())
        .limit(10)
    ).all()
    liked = [title for liked_value, _suitable, title, taste, _clarity in recent if liked_value is True or (taste or 0) >= 4][:3]
    disliked = [title for liked_value, _suitable, title, taste, _clarity in recent if liked_value is False or (taste is not None and taste <= 2)][:3]
    unsuitable = [title for _liked, suitable, title, _taste, _clarity in recent if suitable is False][:3]
    unclear = [title for _liked, _suitable, title, _taste, clarity in recent if clarity is not None and clarity <= 2][:3]
    context = []
    if liked:
        context.append("Ранее пользователю понравились рецепты: " + ", ".join(liked) + ".")
    if disliked:
        context.append("Ранее пользователю не понравились рецепты: " + ", ".join(disliked) + ".")
    if unsuitable:
        context.append("Пользователь отметил как неподходящие рецепты: " + ", ".join(unsuitable) + ".")
    if unclear:
        context.append("Ранее были непонятны инструкции в рецептах: " + ", ".join(unclear) + ". Объясняй приготовление подробнее.")
    return context


@app.get("/api/health")
async def health(response: Response) -> dict[str, str]:
    response.headers["X-SmartBite-Generator"] = "demo" if isinstance(generator, DemoRecipeGenerator) else "ai"
    return {"status": "ok"}


@app.get("/api/admin/analytics", response_model=AnalyticsResponse)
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
    eligible = select(Profile.user_id).where(Profile.collect_statistics.is_(True))
    users_total = db.scalar(select(func.count(User.id)).where(User.id.in_(eligible))) or 0
    users_recent = db.scalar(select(func.count(User.id)).where(User.id.in_(eligible), User.created_at >= since)) or 0
    recipes_total = db.scalar(select(func.count(Recipe.id)).where(Recipe.user_id.in_(eligible))) or 0
    rating_totals = db.execute(
        select(
            func.count(RecipeRating.id),
            func.coalesce(func.sum(case((RecipeRating.liked.is_(True), 1), else_=0)), 0),
            func.coalesce(func.sum(case((RecipeRating.suitable.is_(True), 1), else_=0)), 0),
        ).where(RecipeRating.user_id.in_(eligible))
    ).one()
    top_recipes = db.execute(
        select(
            Recipe.title,
            func.count(RecipeRating.id).label("ratings"),
            func.sum(case((RecipeRating.liked.is_(True), 1), else_=0)).label("likes"),
            func.sum(case((RecipeRating.suitable.is_(True), 1), else_=0)).label("suitable"),
        )
        .join(RecipeRating, RecipeRating.recipe_id == Recipe.id)
        .where(Recipe.user_id.in_(eligible))
        .group_by(Recipe.title)
        .order_by(
            func.sum(case((RecipeRating.liked.is_(True), 1), else_=0)).desc(),
            func.count(RecipeRating.id).desc(),
        )
        .limit(5)
    ).all()
    return AnalyticsResponse(
        users_total=users_total,
        users_last_30_days=users_recent,
        recipes_total=recipes_total,
        ratings_total=rating_totals[0],
        likes_total=rating_totals[1],
        suitable_total=rating_totals[2],
        popular_recipes=[
            PopularRecipeStat(title=row.title, ratings=row.ratings, likes=row.likes, suitable=row.suitable)
            for row in top_recipes
        ],
    )


@app.post("/api/v1/recipes/generate", response_model=MvpRecipeResponse)
async def generate_mvp_recipe(request: MvpGenerateRequest, http_request: Request) -> JSONResponse:
    try:
        chosen_generator, chosen_reviewer = _runtime(request.provider)
        command = GenerateRecipeCommand(
            provider=request.provider,
            mode=request.mode,
            products=[item.strip() for item in request.products if item.strip()],
            description=request.description.strip() if request.description else None,
            preferences=[item.strip() for item in request.preferences if item.strip()],
            exclusions=[item.strip() for item in request.exclusions if item.strip()],
            difficulty=request.difficulty,
            equipment=request.equipment,
            request_context=request.request_context,
            ai_review_enabled=request.ai_review_enabled,
        )
        candidate = await generation_runner.run(generate_recipe_use_case, command, chosen_generator, chosen_reviewer)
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
                "message": str(error),
                "request_id": http_request.state.request_id,
            },
        )
    except RecipeRefusedError as error:
        return JSONResponse(
            status_code=422,
            content={
                "code": "RECIPE_REJECTED",
                "message": str(error),
                "request_id": http_request.state.request_id,
            },
        )
    except RecipeGenerationError:
        return JSONResponse(
            status_code=503,
            content={
                "code": "GENERATOR_UNAVAILABLE",
                "message": "Не удалось получить рецепт. Проверьте запрос и попробуйте ещё раз.",
                "request_id": http_request.state.request_id,
            },
        )
    response = MvpRecipeResponse(
        mode=request.mode,
        title=candidate.title,
        ingredients=[IngredientResponse(name=item.name, quantity=item.quantity) for item in candidate.ingredients],
        preparation_time_minutes=candidate.preparation_time_minutes,
        steps=[_step_response(item) for item in candidate.steps],
        missing_products=candidate.missing_products,
        difficulty=candidate.difficulty,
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
) -> JSONResponse:
    """Обособленный сценарий показа: подбор рецепта только из введённых продуктов."""
    return await generate_mvp_recipe(
        MvpGenerateRequest(products=request.products, exclusions=request.exclusions, request_context=request.request_context),
        http_request,
    )


def profile_response(user: User) -> ProfileResponse:
    profile = user.profile
    data = {"provider": profile.provider if profile else "default"}
    for name in ("preferences", "exclusions", "allergies", "conditions", "medications"):
        data[name] = getattr(profile, name) if profile else []
    for name in ("use_preferences", "learn_from_feedback", "collect_statistics", "save_history"):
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
    for name, value in values.model_dump(exclude_unset=True).items():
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
    personal = personal_context(profile, _feedback_preferences(db, user.id) if profile and profile.learn_from_feedback else [], allow_health_context=_health_context_allowed())
    preferences, exclusions = personal.preferences, personal.exclusions
    try:
        candidate = await generation_runner.run(
            generate_recipe_use_case,
            GenerateRecipeCommand(
                mode=request.mode,
                products=products,
                description=description,
                preferences=preferences + [item.strip() for item in request.preferences if item.strip()],
                exclusions=exclusions + [item.strip() for item in request.exclusions if item.strip()],
                difficulty=request.difficulty,
                equipment=request.equipment,
                request_context=request.request_context,
                ai_review_enabled=request.ai_review_enabled if request.ai_review_enabled is not None else bool(profile and profile.ai_review_enabled),
                health_context=personal.health_context,
                provider=provider,
            ),
            chosen_generator, chosen_reviewer,
        )
    except RecipeSafetyCheckError as error:
        raise HTTPException(status_code=503, detail=str(error)) from error
    except RecipeRequestError as error:
        raise HTTPException(status_code=422, detail=str(error)) from error
    except RecipeRefusedError as error:
        raise HTTPException(status_code=422, detail=str(error)) from error
    except RecipeGenerationError as error:
        raise HTTPException(status_code=503, detail="Не удалось получить рецепт. Попробуйте ещё раз.") from error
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
        requested_difficulty=candidate.difficulty,
        equipment=candidate.equipment or [],
        request_context=candidate.request_context,
        review_status=candidate.review_status,
        provider=provider,
    )
    if profile and not profile.save_history:
        recipe.is_saved = False
        return recipe_response(recipe)
    has_previous_request = db.scalar(select(UsageEvent.id).where(UsageEvent.user_id == user.id).limit(1))
    db.add(recipe)
    db.flush()
    if not profile or profile.collect_statistics:
        db.add(
          UsageEvent(
            user_id=user.id,
            event_type="recipe_shown_repeat" if has_previous_request else "recipe_shown_first",
            occurred_at=utc_now(),
          )
        )
    db.commit()
    db.refresh(recipe)
    return recipe_response(recipe)


@app.get("/api/recipes/page", response_model=RecipePage)
async def paged_recipes(
    kind: Literal["history", "saved"] = "history",
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=12, ge=1, le=50),
    q: str = Query(default="", max_length=100),
    user: User = Depends(current_user), db: Session = Depends(get_db),
) -> RecipePage:
    filters = [Recipe.user_id == user.id]
    if kind == "saved":
        filters.append(Recipe.is_saved.is_(True))
    search = q.strip()
    if search:
        pattern = "%" + search.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"
        filters.append(Recipe.title.ilike(pattern, escape="\\") | Recipe.ingredient_rows.any(RecipeIngredientRow.name.ilike(pattern, escape="\\")))
    total = db.scalar(select(func.count(Recipe.id)).where(*filters)) or 0
    query = select(Recipe).where(*filters).order_by(Recipe.created_at.desc(), Recipe.id.desc())
    query = query.options(*(selectinload(getattr(Recipe, name)) for name in (
        "rating", "input_product_rows", "ingredient_rows", "step_rows", "missing_product_rows", "equipment_rows", "request_settings")))
    records = db.scalars(query.offset((page - 1) * page_size).limit(page_size)).all()
    return RecipePage(items=[recipe_response(record, record.rating) for record in records],
                      total=total, page=page, page_size=page_size, pages=max(1, (total + page_size - 1) // page_size))


@app.post("/api/recipes/import", response_model=RecipeResponse, status_code=201)
async def save_transient_recipe(request: SaveTransientRequest, user: User = Depends(current_user), db: Session = Depends(get_db)) -> RecipeResponse:
    personal = personal_context(user.profile, [], allow_health_context=_health_context_allowed())
    source = request.source
    _, chosen_reviewer = _runtime(source.provider)

    class SuppliedGenerator:
        def generate(self, *_args):
            return request.recipe.to_draft()

    try:
        candidate = await generation_runner.run(generate_recipe_use_case, GenerateRecipeCommand(
            mode=source.mode, products=source.products, description=source.description,
            preferences=personal.preferences + source.preferences, exclusions=personal.exclusions + source.exclusions,
            difficulty=source.difficulty, equipment=source.equipment, request_context=source.request_context,
            ai_review_enabled=source.ai_review_enabled or bool(user.profile and user.profile.ai_review_enabled),
            health_context=personal.health_context,
        ), SuppliedGenerator(), chosen_reviewer)
    except RecipeSafetyCheckError as error:
        raise HTTPException(503, detail=str(error)) from error
    except RecipeRequestError as error:
        raise HTTPException(422, detail=str(error)) from error
    except (GenerationBusy, GenerationTimedOut) as error:
        raise HTTPException(503, detail="Проверка занята. Попробуйте позже.") from error
    record = Recipe(user_id=user.id, mode=source.mode, is_saved=True,
        input_products=source.products, description=source.description,
        request_preferences=source.preferences, request_exclusions=source.exclusions,
        title=candidate.title, ingredients=[dict(name=item.name, quantity=item.quantity) for item in candidate.ingredients],
        steps=[dict(instruction=item.instruction, duration_minutes=item.duration_minutes) for item in candidate.steps],
        preparation_time_minutes=candidate.preparation_time_minutes, missing_products=candidate.missing_products,
        requested_difficulty=candidate.difficulty, equipment=candidate.equipment or [], request_context=candidate.request_context,
        review_status=candidate.review_status, provider=source.provider)
    db.add(record)
    db.commit()
    db.refresh(record)
    return recipe_response(record)


@app.get("/api/recipes", response_model=list[RecipeResponse])
async def list_recipes(user: User = Depends(current_user), db: Session = Depends(get_db)) -> list[RecipeResponse]:
    records = db.scalars(
        select(Recipe).where(Recipe.user_id == user.id, Recipe.is_saved.is_(True)).order_by(Recipe.created_at.desc())
    ).all()
    return [recipe_response(record, record.rating) for record in records]


@app.get("/api/recipes/history", response_model=list[RecipeResponse])
async def recipe_history(user: User = Depends(current_user), db: Session = Depends(get_db)) -> list[RecipeResponse]:
    records = db.scalars(
        select(Recipe).where(Recipe.user_id == user.id).order_by(Recipe.created_at.desc())
    ).all()
    return [recipe_response(record, record.rating) for record in records]


async def _run_refinement(command: RefineRecipeCommand):
    chosen_generator, chosen_reviewer = _runtime(command.request.provider)
    try:
        return await generation_runner.run(refine_recipe_use_case, command, chosen_generator, chosen_reviewer)
    except RecipeSafetyCheckError as error:
        raise HTTPException(status_code=503, detail=str(error)) from error
    except (RecipeRequestError, RecipeRefusedError) as error:
        raise HTTPException(status_code=422, detail=str(error)) from error
    except RecipeGenerationError as error:
        raise HTTPException(status_code=503, detail="Не удалось изменить рецепт. Попробуйте ещё раз.") from error
    except GenerationBusy as error:
        raise HTTPException(status_code=503, detail="Сервис генерации занят. Попробуйте позже.") from error
    except GenerationTimedOut as error:
        raise HTTPException(status_code=503, detail="Генератор не ответил вовремя. Попробуйте позже.") from error


@app.post("/api/v1/recipes/refine", response_model=MvpRecipeResponse, responses={503: {"description": "Генератор или проверка временно недоступны"}})
async def refine_anonymous_recipe(request: AnonymousRefineRequest) -> MvpRecipeResponse:
    source = request.source
    candidate = await _run_refinement(RefineRecipeCommand(
        source=request.recipe.to_draft(),
        request=GenerateRecipeCommand(**source.model_dump()),
        scope=request.scope,
        instruction=request.instruction,
    ))
    return MvpRecipeResponse(
        mode=source.mode, title=candidate.title,
        ingredients=[IngredientResponse(name=item.name, quantity=item.quantity) for item in candidate.ingredients],
        preparation_time_minutes=candidate.preparation_time_minutes,
        steps=[_step_response(item) for item in candidate.steps],
        missing_products=candidate.missing_products,
        difficulty=candidate.difficulty, equipment=candidate.equipment or [],
        request_context=candidate.request_context, provider=source.provider, review_status=candidate.review_status, warning=USER_WARNING,
        generator="demo" if (source.provider == "default" and isinstance(generator, DemoRecipeGenerator)) else "ai",
    )


@app.post("/api/recipes/refine-transient", response_model=MvpRecipeResponse)
async def refine_transient_recipe(request: AnonymousRefineRequest, user: User = Depends(current_user), db: Session = Depends(get_db)) -> MvpRecipeResponse:
    source = request.source
    profile = user.profile
    personal = personal_context(profile, _feedback_preferences(db, user.id) if profile and profile.learn_from_feedback else [], allow_health_context=_health_context_allowed())
    candidate = await _run_refinement(RefineRecipeCommand(
        source=request.recipe.to_draft(),
        request=GenerateRecipeCommand(mode=source.mode, products=source.products, description=source.description,
            preferences=personal.preferences + source.preferences, exclusions=personal.exclusions + source.exclusions,
            difficulty=source.difficulty, equipment=source.equipment, request_context=source.request_context,
            ai_review_enabled=source.ai_review_enabled or bool(profile and profile.ai_review_enabled), health_context=personal.health_context, provider=source.provider),
        scope=request.scope, instruction=request.instruction))
    return MvpRecipeResponse(mode=source.mode, title=candidate.title,
        ingredients=[IngredientResponse(name=item.name, quantity=item.quantity) for item in candidate.ingredients],
        steps=[_step_response(item) for item in candidate.steps], preparation_time_minutes=candidate.preparation_time_minutes,
        missing_products=candidate.missing_products, difficulty=candidate.difficulty, equipment=candidate.equipment or [],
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
        difficulty=request.difficulty if "difficulty" in request.model_fields_set else source.requested_difficulty,
        equipment=request.equipment if "equipment" in request.model_fields_set else source.equipment,
        request_context=request.request_context if "request_context" in request.model_fields_set else source.request_context,
        ai_review_enabled=request.ai_review_enabled if request.ai_review_enabled is not None else bool(profile and profile.ai_review_enabled),
        health_context=personal.health_context,
        provider=request.provider or source.provider,
    )
    candidate = await _run_refinement(RefineRecipeCommand(
        source=RecipeDraft(
            title=source.title,
            ingredients=[RecipeIngredient(**item) for item in source.ingredients],
            steps=[RecipeStep(**item) for item in source.steps],
            preparation_time_minutes=source.preparation_time_minutes,
            missing_products=source.missing_products,
        ),
        request=command, scope=request.scope, instruction=request.instruction,
    ))
    refined = Recipe(
        user_id=user.id, parent_recipe_id=source.id, mode=source.mode,
        input_products=source.input_products, description=source.description,
        request_preferences=source.request_preferences, request_exclusions=source.request_exclusions,
        title=candidate.title,
        ingredients=[{"name": item.name, "quantity": item.quantity} for item in candidate.ingredients],
        preparation_time_minutes=candidate.preparation_time_minutes,
        steps=[{"instruction": item.instruction, "duration_minutes": item.duration_minutes} for item in candidate.steps],
        missing_products=candidate.missing_products,
        requested_difficulty=candidate.difficulty,
        equipment=candidate.equipment or [], request_context=candidate.request_context,
        review_status=candidate.review_status,
        provider=command.provider,
    )
    if profile and not profile.save_history:
        refined.is_saved = False
        return recipe_response(refined)
    db.add(refined)
    db.commit()
    db.refresh(refined)
    return recipe_response(refined)


@app.post("/api/recipes/{recipe_id}/share", response_model=ShareResponse)
async def share_recipe(
    recipe_id: int,
    request: Request,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> ShareResponse:
    record = db.scalar(select(Recipe).where(Recipe.id == recipe_id, Recipe.user_id == user.id))
    if record is None:
        raise HTTPException(status_code=404, detail="Рецепт не найден.")
    exclusions = (user.profile.exclusions + user.profile.allergies if user.profile else []) + record.request_exclusions
    check = check_ingredients([item["name"] for item in record.ingredients], exclusions)
    if not check.allowed:
        raise HTTPException(status_code=422, detail="Рецепт не прошёл повторную проверку и не опубликован.")
    if record.share_token is None:
        record.share_token = secrets.token_urlsafe(24)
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
    record = db.scalar(select(Recipe).where(Recipe.id == recipe_id, Recipe.user_id == user.id))
    if record is None:
        raise HTTPException(status_code=404, detail="Рецепт не найден.")
    record.share_token = None
    db.commit()


@app.get("/api/shared/recipes/{share_token}", response_model=SharedRecipeResponse)
async def read_shared_recipe(share_token: str, db: Session = Depends(get_db)) -> SharedRecipeResponse:
    record = db.scalar(select(Recipe).where(Recipe.share_token == share_token))
    if record is None:
        raise HTTPException(status_code=404, detail="Ссылка недействительна или отозвана.")
    exclusions = (record.user.profile.exclusions + record.user.profile.allergies if record.user and record.user.profile else []) + record.request_exclusions
    check = check_ingredients([item["name"] for item in record.ingredients], exclusions)
    if not check.allowed:
        raise HTTPException(status_code=404, detail="Рецепт больше недоступен по этой ссылке.")
    return SharedRecipeResponse(
        title=record.title,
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
    record = db.scalar(select(Recipe).where(Recipe.id == recipe_id, Recipe.user_id == user.id))
    if record is None:
        raise HTTPException(status_code=404, detail="Рецепт не найден.")
    exclusions = (user.profile.exclusions + user.profile.allergies if user.profile else []) + record.request_exclusions
    check = check_ingredients([item["name"] if isinstance(item, dict) else item for item in record.ingredients], exclusions)
    if not check.allowed:
        raise HTTPException(status_code=422, detail="Рецепт не прошёл повторную проверку и не сохранён.")
    record.is_saved = True
    db.commit()
    db.refresh(record)
    return recipe_response(record, record.rating)


@app.get("/api/recipes/{recipe_id}", response_model=RecipeResponse)
async def get_recipe(
    recipe_id: int,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> RecipeResponse:
    record = db.scalar(select(Recipe).where(Recipe.id == recipe_id, Recipe.user_id == user.id))
    if record is None:
        raise HTTPException(status_code=404, detail="Рецепт не найден.")
    exclusions = (user.profile.exclusions + user.profile.allergies if user.profile else []) + record.request_exclusions
    check = check_ingredients([item["name"] if isinstance(item, dict) else item for item in record.ingredients], exclusions)
    if not check.allowed:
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
    record = db.scalar(select(Recipe).where(Recipe.id == recipe_id, Recipe.user_id == user.id))
    if record is None:
        raise HTTPException(status_code=404, detail="Рецепт не найден.")
    provided_feedback = rating.model_dump(exclude_unset=True)
    if not provided_feedback or all(
        value is None or (key == "review" and not value.strip())
        for key, value in provided_feedback.items()
    ):
        raise HTTPException(status_code=422, detail="Укажите оценку, соответствие рецепта или отзыв.")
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
    db.commit()
    db.refresh(record)
    return recipe_response(record, record.rating)


@app.delete("/api/recipes/{recipe_id}/save", response_model=RecipeResponse)
async def unsave_recipe(recipe_id: int, user: User = Depends(current_user), db: Session = Depends(get_db)) -> RecipeResponse:
    record = db.scalar(select(Recipe).where(Recipe.id == recipe_id, Recipe.user_id == user.id))
    if record is None:
        raise HTTPException(404, detail="Рецепт не найден.")
    record.is_saved = False
    db.commit()
    return recipe_response(record, record.rating)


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

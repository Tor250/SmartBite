import secrets
from os import getenv
from typing import Annotated, Literal

from fastapi import Depends, FastAPI, HTTPException, Request, Response
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import BaseModel, ConfigDict, Field
from datetime import timedelta

from sqlalchemy import case, func, select
from sqlalchemy.orm import Session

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
from .models import Profile, Recipe, RecipeRating, UsageEvent, User, utc_now
from .observability import RequestLoggingMiddleware, configure_logging
from .safety import check_ingredients


configure_logging()
app = FastAPI(title="SmartBite API", version="1.0.0")
app.include_router(account_router)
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
generation_runner = GenerationRunner()
USER_WARNING = (
    "Проверка учитывает только названия из ограниченного словаря. "
    "Она не выявляет скрытые компоненты и следы перекрёстного загрязнения "
    "и не является медицинской гарантией."
)


class ProfileUpdate(BaseModel):
    preferences: list[str] = Field(default_factory=list, max_length=30)
    exclusions: list[str] = Field(default_factory=list, max_length=30)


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


class MvpGenerateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    mode: Literal["from_products", "preferences"] = "from_products"
    products: list[Annotated[str, Field(min_length=1, max_length=100)]] = Field(default_factory=list, max_length=40)
    exclusions: list[Annotated[str, Field(min_length=1, max_length=100)]] = Field(default_factory=list, max_length=30)
    preferences: list[Annotated[str, Field(min_length=1, max_length=100)]] = Field(default_factory=list, max_length=30)
    description: str | None = Field(default=None, max_length=1000)
    difficulty: int | None = Field(default=None, ge=1, le=5)
    equipment: list[Annotated[str, Field(min_length=1, max_length=80)]] = Field(default_factory=list, max_length=12)
    request_context: str | None = Field(default=None, max_length=1000)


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


class RatingRequest(BaseModel):
    suitable: bool | None = None
    liked: bool | None = None
    review: str | None = Field(default=None, max_length=1000)


class RefineRecipeRequest(BaseModel):
    scope: Literal["clarify", "adjust", "replace"]
    instruction: str = Field(min_length=1, max_length=1000)
    difficulty: int | None = Field(default=None, ge=1, le=5)
    equipment: list[Annotated[str, Field(min_length=1, max_length=80)]] = Field(default_factory=list, max_length=12)
    request_context: str | None = Field(default=None, max_length=1000)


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
    id: int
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
        generator="demo" if isinstance(generator, DemoRecipeGenerator) else "ai",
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
        select(RecipeRating.liked, RecipeRating.suitable, Recipe.title)
        .join(Recipe, Recipe.id == RecipeRating.recipe_id)
        .where(RecipeRating.user_id == user_id)
        .order_by(RecipeRating.created_at.desc())
        .limit(10)
    ).all()
    liked = [title for liked_value, _suitable, title in recent if liked_value is True][:3]
    disliked = [title for liked_value, _suitable, title in recent if liked_value is False][:3]
    unsuitable = [title for _liked, suitable, title in recent if suitable is False][:3]
    context = []
    if liked:
        context.append("Ранее пользователю понравились рецепты: " + ", ".join(liked) + ".")
    if disliked:
        context.append("Ранее пользователю не понравились рецепты: " + ", ".join(disliked) + ".")
    if unsuitable:
        context.append("Пользователь отметил как неподходящие рецепты: " + ", ".join(unsuitable) + ".")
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
    users_total = db.scalar(select(func.count(User.id))) or 0
    users_recent = db.scalar(select(func.count(User.id)).where(User.created_at >= since)) or 0
    recipes_total = db.scalar(select(func.count(Recipe.id))) or 0
    rating_totals = db.execute(
        select(
            func.count(RecipeRating.id),
            func.coalesce(func.sum(case((RecipeRating.liked.is_(True), 1), else_=0)), 0),
            func.coalesce(func.sum(case((RecipeRating.suitable.is_(True), 1), else_=0)), 0),
        )
    ).one()
    top_recipes = db.execute(
        select(
            Recipe.title,
            func.count(RecipeRating.id).label("ratings"),
            func.sum(case((RecipeRating.liked.is_(True), 1), else_=0)).label("likes"),
            func.sum(case((RecipeRating.suitable.is_(True), 1), else_=0)).label("suitable"),
        )
        .join(RecipeRating, RecipeRating.recipe_id == Recipe.id)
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
        command = GenerateRecipeCommand(
            mode=request.mode,
            products=[item.strip() for item in request.products if item.strip()],
            description=request.description.strip() if request.description else None,
            preferences=[item.strip() for item in request.preferences if item.strip()],
            exclusions=[item.strip() for item in request.exclusions if item.strip()],
            difficulty=request.difficulty,
            equipment=request.equipment,
            request_context=request.request_context,
        )
        candidate = await generation_runner.run(generate_recipe_use_case, command, generator)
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
        warning=USER_WARNING,
        generator="demo" if isinstance(generator, DemoRecipeGenerator) else "ai",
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


@app.get("/api/profile", response_model=ProfileResponse)
async def get_profile(user: User = Depends(current_user)) -> ProfileResponse:
    profile = user.profile or Profile(user_id=user.id, preferences=[], exclusions=[])
    return ProfileResponse(email=user.email, preferences=profile.preferences, exclusions=profile.exclusions)


@app.put("/api/profile", response_model=ProfileResponse)
async def update_profile(
    values: ProfileUpdate,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> ProfileResponse:
    preferences = [item.strip() for item in values.preferences if item.strip()]
    exclusions = [item.strip() for item in values.exclusions if item.strip()]
    if any(len(item) > 100 for item in preferences + exclusions):
        raise HTTPException(status_code=422, detail="Каждое значение должно быть короче 100 символов.")
    profile = user.profile
    if profile is None:
        profile = Profile(user_id=user.id)
        db.add(profile)
    profile.preferences = preferences
    profile.exclusions = exclusions
    db.commit()
    return ProfileResponse(email=user.email, preferences=preferences, exclusions=exclusions)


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
    products = [item.strip() for item in request.products if item.strip()]
    description = request.description.strip() if request.description else None
    preferences = (user.profile.preferences if user.profile else []) + _feedback_preferences(db, user.id)
    exclusions = user.profile.exclusions if user.profile else []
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
            ),
            generator,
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
    )
    has_previous_request = db.scalar(select(UsageEvent.id).where(UsageEvent.user_id == user.id).limit(1))
    db.add(recipe)
    db.flush()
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
    try:
        return await generation_runner.run(refine_recipe_use_case, command, generator)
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
        request_context=candidate.request_context, warning=USER_WARNING,
        generator="demo" if isinstance(generator, DemoRecipeGenerator) else "ai",
    )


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
    command = GenerateRecipeCommand(
        mode=source.mode,
        products=source.input_products,
        description=source.description,
        preferences=(profile.preferences if profile else []) + source.request_preferences + _feedback_preferences(db, user.id),
        exclusions=(profile.exclusions if profile else []) + source.request_exclusions,
        difficulty=request.difficulty if "difficulty" in request.model_fields_set else source.requested_difficulty,
        equipment=request.equipment if "equipment" in request.model_fields_set else source.equipment,
        request_context=request.request_context if "request_context" in request.model_fields_set else source.request_context,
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
    )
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
    exclusions = (user.profile.exclusions if user.profile else []) + record.request_exclusions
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
    exclusions = (record.user.profile.exclusions if record.user and record.user.profile else []) + record.request_exclusions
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
    exclusions = (user.profile.exclusions if user.profile else []) + record.request_exclusions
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
    exclusions = (user.profile.exclusions if user.profile else []) + record.request_exclusions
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
        ))
    else:
        if "suitable" in provided_feedback:
            record.rating.suitable = rating.suitable
        if "liked" in provided_feedback:
            record.rating.liked = rating.liked
        if "review" in provided_feedback:
            record.rating.review = rating.review.strip() if rating.review else None
        record.rating.created_at = utc_now()
    db.commit()
    db.refresh(record)
    return recipe_response(record, record.rating)

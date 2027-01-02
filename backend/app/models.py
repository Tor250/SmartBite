from datetime import date, datetime, timezone

from sqlalchemy import Boolean, CheckConstraint, Date, DateTime, Float, ForeignKey, ForeignKeyConstraint, Index, Integer, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column, relationship

from .database import Base


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


class User(Base):
    __tablename__ = "users"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    email: Mapped[str] = mapped_column(String(320), unique=True, index=True)
    password_salt: Mapped[str] = mapped_column(String(64))
    password_hash: Mapped[str] = mapped_column(String(128))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)
    email_verified_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    email_codes: Mapped[list["EmailCodeRow"]] = relationship(
        cascade="all, delete-orphan"
    )

    profile: Mapped["Profile"] = relationship(
        back_populates="user", cascade="all, delete-orphan", uselist=False
    )
    sessions: Mapped[list["LoginSession"]] = relationship(
        back_populates="user", cascade="all, delete-orphan"
    )
    recipes: Mapped[list["Recipe"]] = relationship(
        back_populates="user", cascade="all, delete-orphan"
    )
    recipe_imports: Mapped[list["RecipeImportOperation"]] = relationship(
        back_populates="user", cascade="all, delete-orphan"
    )
    usage_events: Mapped[list["UsageEvent"]] = relationship(
        back_populates="user", cascade="all, delete-orphan"
    )
    week_plans: Mapped[list["WeekPlan"]] = relationship(cascade="all, delete-orphan")


class WeekPlan(Base):
    """Версия недели сохраняется и после её очистки: старый клиент не создаст её заново."""
    __tablename__ = "week_plans"
    __table_args__ = (
        UniqueConstraint("user_id", "week", name="uq_week_plan_owner_week"),
        CheckConstraint("version BETWEEN 1 AND 2147483647", name="ck_week_plan_version"),
    )
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    week: Mapped[date] = mapped_column(Date)
    version: Mapped[int] = mapped_column(Integer)
    entries: Mapped[list["WeekPlanEntry"]] = relationship(cascade="all, delete-orphan", order_by="WeekPlanEntry.slot")


class WeekPlanEntry(Base):
    __tablename__ = "week_plan_entries"
    __table_args__ = (
        CheckConstraint("slot BETWEEN 0 AND 20", name="ck_week_entry_slot"),
        CheckConstraint("batches BETWEEN 1 AND 10", name="ck_week_entry_batches"),
    )
    plan_id: Mapped[int] = mapped_column(ForeignKey("week_plans.id", ondelete="CASCADE"), primary_key=True)
    slot: Mapped[int] = mapped_column(Integer, primary_key=True)
    recipe_id: Mapped[int | None] = mapped_column(ForeignKey("recipes.id", ondelete="SET NULL"), nullable=True, index=True)
    batches: Mapped[int] = mapped_column(Integer)
    done: Mapped[bool] = mapped_column(Boolean)
    recipe: Mapped["Recipe | None"] = relationship(back_populates="week_entries")


class OperationMetric(Base):
    """Только технические поля и закрытые категории, без вводных и ответа модели."""
    __tablename__ = "operation_metrics"
    __table_args__ = (
        Index("ix_operation_metrics_occurred_id", "occurred_at", "id"),
        Index("ix_operation_metrics_user_occurred", "user_id", "occurred_at"),
        Index("ix_operation_metrics_presentation_hash", "presentation_hash", unique=True),
        Index("ix_operation_metrics_presented_at", "presented_at"),
        CheckConstraint("calls >= 0 AND attempts >= 0 AND finished_attempts >= 0", name="ck_metric_calls"),
        CheckConstraint("http_429 >= 0 AND http_503 >= 0 AND duration_ms >= 0", name="ck_metric_counters"),
    )
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), nullable=True)
    occurred_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)
    operation: Mapped[str] = mapped_column(String(20))
    mode: Mapped[str] = mapped_column(String(20))
    provider: Mapped[str] = mapped_column(String(12))
    outcome: Mapped[str] = mapped_column(String(24))
    duration_ms: Mapped[float] = mapped_column(Float)
    calls: Mapped[int] = mapped_column(Integer)
    attempts: Mapped[int] = mapped_column(Integer)
    finished_attempts: Mapped[int] = mapped_column(Integer)
    http_429: Mapped[int] = mapped_column(Integer)
    http_503: Mapped[int] = mapped_column(Integer)
    recovered_request: Mapped[bool] = mapped_column(Boolean)
    input_token_calls: Mapped[int] = mapped_column(Integer)
    output_token_calls: Mapped[int] = mapped_column(Integer)
    input_tokens: Mapped[int | None] = mapped_column(Integer, nullable=True)
    output_tokens: Mapped[int | None] = mapped_column(Integer, nullable=True)
    thought_tokens: Mapped[int | None] = mapped_column(Integer, nullable=True)
    total_tokens: Mapped[int | None] = mapped_column(Integer, nullable=True)
    presentation_hash: Mapped[str | None] = mapped_column(String(64), nullable=True)
    presented_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    difficulty: Mapped[int | None] = mapped_column(Integer, nullable=True)
    difficulty_min: Mapped[int | None] = mapped_column(Integer, nullable=True)
    difficulty_max: Mapped[int | None] = mapped_column(Integer, nullable=True)
    equipment: Mapped[str] = mapped_column(String(100))


class ProductActivity(Base):
    """Факты действий: без текста рецепта/отзыва и без восстановления прошлого."""
    __tablename__ = "product_activity"
    __table_args__ = (
        Index("ix_product_activity_occurred_id", "occurred_at", "id"),
        Index("ix_product_activity_user_occurred", "user_id", "occurred_at"),
        CheckConstraint("event_type IN ('saved', 'rated', 'share_created')", name="ck_activity_type"),
        CheckConstraint("taste_score IS NULL OR (taste_score >= 1 AND taste_score <= 5)", name="ck_activity_taste"),
        CheckConstraint("clarity_score IS NULL OR (clarity_score >= 1 AND clarity_score <= 5)", name="ck_activity_clarity"),
    )
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    recipe_id: Mapped[int] = mapped_column(ForeignKey("recipes.id", ondelete="CASCADE"))
    occurred_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)
    event_type: Mapped[str] = mapped_column(String(20))
    liked: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    suitable: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    taste_score: Mapped[int | None] = mapped_column(Integer, nullable=True)
    clarity_score: Mapped[int | None] = mapped_column(Integer, nullable=True)


class EmailCodeRow(Base):
    __tablename__ = "email_codes"
    __table_args__ = (
        CheckConstraint("purpose IN ('email_verification', 'password_reset', 'login')", name="ck_email_code_purpose"),
        CheckConstraint("delivery_status IN ('pending', 'accepted', 'failed')", name="ck_email_code_delivery"),
        CheckConstraint("failed_attempts >= 0 AND revision >= 0", name="ck_email_code_counters"),
    )

    email: Mapped[str] = mapped_column(ForeignKey("users.email", ondelete="CASCADE"), primary_key=True)
    purpose: Mapped[str] = mapped_column(String(30), primary_key=True)
    digest: Mapped[str] = mapped_column(String(64))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    delivery_status: Mapped[str] = mapped_column(String(12))
    failed_attempts: Mapped[int] = mapped_column(Integer)
    consumed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    issue_id: Mapped[str] = mapped_column(String(32))
    revision: Mapped[int] = mapped_column(Integer)


class Profile(Base):
    __tablename__ = "profiles"
    __table_args__ = (UniqueConstraint("user_id"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    provider: Mapped[str] = mapped_column(String(20), default="default", server_default="default")
    use_preferences: Mapped[bool] = mapped_column(Boolean, default=True, server_default="1")
    learn_from_feedback: Mapped[bool] = mapped_column(Boolean, default=True, server_default="1")
    collect_statistics: Mapped[bool] = mapped_column(Boolean, default=True, server_default="1")
    save_history: Mapped[bool] = mapped_column(Boolean, default=True, server_default="1")
    ai_review_enabled: Mapped[bool] = mapped_column(Boolean, default=False, server_default="0")
    share_health_context: Mapped[bool] = mapped_column(Boolean, default=False, server_default="0")

    user: Mapped[User] = relationship(back_populates="profile")
    settings: Mapped[list["ProfileSetting"]] = relationship(
        back_populates="profile",
        cascade="all, delete-orphan",
        order_by="(ProfileSetting.kind, ProfileSetting.position)",
    )

    @property
    def preferences(self) -> list[str]:
        return self._settings_for("preference")

    @preferences.setter
    def preferences(self, values: list[str]) -> None:
        self._replace_settings("preference", values)

    @property
    def exclusions(self) -> list[str]:
        return self._settings_for("exclusion")

    @exclusions.setter
    def exclusions(self, values: list[str]) -> None:
        self._replace_settings("exclusion", values)

    def _settings_for(self, kind: str) -> list[str]:
        return [item.value for item in self.settings if item.kind == kind]

    def _replace_settings(self, kind: str, values: list[str]) -> None:
        retained = [item for item in self.settings if item.kind != kind]
        replacements = [
            ProfileSetting(kind=kind, position=position, value=value)
            for position, value in enumerate(values)
        ]
        self.settings = retained + replacements

    allergies = property(lambda self: self._settings_for("allergy"), lambda self, values: self._replace_settings("allergy", values))
    conditions = property(lambda self: self._settings_for("condition"), lambda self, values: self._replace_settings("condition", values))
    medications = property(lambda self: self._settings_for("medication"), lambda self, values: self._replace_settings("medication", values))


class ProfileSetting(Base):
    __tablename__ = "profile_settings"
    __table_args__ = (
        CheckConstraint("kind IN ('preference', 'exclusion', 'allergy', 'condition', 'medication')", name="ck_profile_setting_kind"),
    )

    profile_id: Mapped[int] = mapped_column(
        ForeignKey("profiles.id", ondelete="CASCADE"), primary_key=True
    )
    kind: Mapped[str] = mapped_column(String(20), primary_key=True)
    position: Mapped[int] = mapped_column(Integer, primary_key=True)
    value: Mapped[str] = mapped_column(String(100))

    profile: Mapped[Profile] = relationship(back_populates="settings")


class LoginSession(Base):
    __tablename__ = "login_sessions"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    token_hash: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)

    user: Mapped[User] = relationship(back_populates="sessions")


class Recipe(Base):
    __tablename__ = "recipes"
    __table_args__ = (
        Index("ix_recipes_user_created_id", "user_id", "created_at", "id"),
        CheckConstraint("estimated_difficulty BETWEEN 1 AND 5", name="ck_recipe_estimated_difficulty"),
        CheckConstraint("personal_difficulty BETWEEN 1 AND 5", name="ck_recipe_personal_difficulty"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    mode: Mapped[str] = mapped_column(String(30))
    is_saved: Mapped[bool] = mapped_column(Boolean, default=False, index=True)
    description: Mapped[str | None] = mapped_column(String(1000), nullable=True)
    title: Mapped[str] = mapped_column(String(200))
    provider: Mapped[str] = mapped_column(String(20), default="default", server_default="default")
    review_status: Mapped[str] = mapped_column(String(20), default="not_requested", server_default="not_requested")
    preparation_time_minutes: Mapped[int | None] = mapped_column(Integer, nullable=True)
    share_token: Mapped[str | None] = mapped_column(String(64), unique=True, index=True, nullable=True)
    requested_difficulty: Mapped[int | None] = mapped_column(Integer, nullable=True)
    requested_difficulty_min: Mapped[int | None] = mapped_column(Integer, nullable=True)
    requested_difficulty_max: Mapped[int | None] = mapped_column(Integer, nullable=True)
    estimated_difficulty: Mapped[int | None] = mapped_column(Integer, nullable=True)
    personal_difficulty: Mapped[int | None] = mapped_column(Integer, nullable=True)
    request_context: Mapped[str | None] = mapped_column(String(1000), nullable=True)
    parent_recipe_id: Mapped[int | None] = mapped_column(
        ForeignKey("recipes.id", ondelete="SET NULL"), nullable=True, index=True
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)

    user: Mapped[User] = relationship(back_populates="recipes")
    rating: Mapped["RecipeRating"] = relationship(
        back_populates="recipe", cascade="all, delete-orphan", uselist=False
    )
    input_product_rows: Mapped[list["RecipeInputProduct"]] = relationship(
        back_populates="recipe",
        cascade="all, delete-orphan",
        order_by="RecipeInputProduct.position",
    )
    ingredient_rows: Mapped[list["RecipeIngredientRow"]] = relationship(
        back_populates="recipe",
        cascade="all, delete-orphan",
        order_by="RecipeIngredientRow.position",
    )
    step_rows: Mapped[list["RecipeStepRow"]] = relationship(
        back_populates="recipe",
        cascade="all, delete-orphan",
        order_by="RecipeStepRow.position",
    )
    missing_product_rows: Mapped[list["RecipeMissingProduct"]] = relationship(
        back_populates="recipe",
        cascade="all, delete-orphan",
        order_by="RecipeMissingProduct.position",
    )
    equipment_rows: Mapped[list["RecipeEquipment"]] = relationship(
        back_populates="recipe",
        cascade="all, delete-orphan",
        order_by="RecipeEquipment.position",
    )
    request_settings: Mapped[list["RecipeRequestSetting"]] = relationship(
        back_populates="recipe", cascade="all, delete-orphan",
        order_by="(RecipeRequestSetting.kind, RecipeRequestSetting.position)",
    )

    import_operations: Mapped[list["RecipeImportOperation"]] = relationship(back_populates="recipe")
    week_entries: Mapped[list["WeekPlanEntry"]] = relationship(back_populates="recipe")

    nutrition_settings: Mapped["RecipeNutritionSettings | None"] = relationship(
        back_populates="recipe", cascade="all, delete-orphan", uselist=False,
    )

    @property
    def request_preferences(self) -> list[str]:
        return [item.value for item in self.request_settings if item.kind == "preference"]

    @request_preferences.setter
    def request_preferences(self, values: list[str]) -> None:
        self._replace_request_settings("preference", values)

    @property
    def request_exclusions(self) -> list[str]:
        return [item.value for item in self.request_settings if item.kind == "exclusion"]

    @request_exclusions.setter
    def request_exclusions(self, values: list[str]) -> None:
        self._replace_request_settings("exclusion", values)

    def _replace_request_settings(self, kind: str, values: list[str]) -> None:
        self.request_settings = [item for item in self.request_settings if item.kind != kind] + [
            RecipeRequestSetting(kind=kind, position=position, value=value)
            for position, value in enumerate(values)
        ]

    @property
    def input_products(self) -> list[str]:
        return [item.name for item in self.input_product_rows]

    @input_products.setter
    def input_products(self, values: list[str]) -> None:
        self.input_product_rows = [
            RecipeInputProduct(position=position, name=value)
            for position, value in enumerate(values)
        ]

    @property
    def ingredients(self) -> list[dict[str, str | None]]:
        return [
            {"name": item.name, "quantity": item.quantity}
            for item in self.ingredient_rows
        ]

    @ingredients.setter
    def ingredients(self, values: list[dict | str]) -> None:
        rows = []
        for position, item in enumerate(values):
            if isinstance(item, dict):
                name, quantity = item.get("name", ""), item.get("quantity")
            else:
                name, quantity = str(item), None
            rows.append(RecipeIngredientRow(position=position, name=name, quantity=quantity))
        self.ingredient_rows = rows

    @property
    def steps(self) -> list[dict[str, str | int | None]]:
        return [
            {"instruction": item.instruction, "duration_minutes": item.duration_minutes}
            for item in self.step_rows
        ]

    @steps.setter
    def steps(self, values: list[dict | str]) -> None:
        rows = []
        for position, item in enumerate(values):
            if isinstance(item, dict):
                instruction = item.get("instruction", "")
                duration = item.get("duration_minutes")
            else:
                instruction, duration = str(item), None
            rows.append(
                RecipeStepRow(
                    position=position,
                    instruction=instruction,
                    duration_minutes=duration,
                )
            )
        self.step_rows = rows

    @property
    def missing_products(self) -> list[str]:
        return [item.name for item in self.missing_product_rows]

    @missing_products.setter
    def missing_products(self, values: list[str]) -> None:
        self.missing_product_rows = [
            RecipeMissingProduct(position=position, name=value)
            for position, value in enumerate(values)
        ]

    @property
    def equipment(self) -> list[str]:
        return [item.name for item in self.equipment_rows]

    @equipment.setter
    def equipment(self, values: list[str]) -> None:
        self.equipment_rows = [
            RecipeEquipment(position=position, name=value)
            for position, value in enumerate(values)
        ]


class RecipeImportOperation(Base):
    """Ключ явного сохранения; удаление копии оставляет пустую ссылку."""
    __tablename__ = "recipe_import_operations"
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), primary_key=True)
    key_hash: Mapped[str] = mapped_column(String(64), primary_key=True)
    request_hash: Mapped[str] = mapped_column(String(64))
    recipe_id: Mapped[int | None] = mapped_column(ForeignKey("recipes.id", ondelete="SET NULL"), nullable=True, index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)
    user: Mapped[User] = relationship(back_populates="recipe_imports")
    recipe: Mapped["Recipe | None"] = relationship(back_populates="import_operations")


class RecipeRequestSetting(Base):
    __tablename__ = "recipe_request_settings"
    __table_args__ = (
        CheckConstraint("kind IN ('preference', 'exclusion')", name="ck_recipe_request_setting_kind"),
    )

    recipe_id: Mapped[int] = mapped_column(ForeignKey("recipes.id", ondelete="CASCADE"), primary_key=True)
    kind: Mapped[str] = mapped_column(String(20), primary_key=True)
    position: Mapped[int] = mapped_column(Integer, primary_key=True)
    value: Mapped[str] = mapped_column(String(100))
    recipe: Mapped[Recipe] = relationship(back_populates="request_settings")


class RecipeEquipment(Base):
    __tablename__ = "recipe_equipment"

    recipe_id: Mapped[int] = mapped_column(
        ForeignKey("recipes.id", ondelete="CASCADE"), primary_key=True
    )
    position: Mapped[int] = mapped_column(Integer, primary_key=True)
    name: Mapped[str] = mapped_column(String(80))

    recipe: Mapped[Recipe] = relationship(back_populates="equipment_rows")


class RecipeInputProduct(Base):
    __tablename__ = "recipe_input_products"

    recipe_id: Mapped[int] = mapped_column(
        ForeignKey("recipes.id", ondelete="CASCADE"), primary_key=True
    )
    position: Mapped[int] = mapped_column(Integer, primary_key=True)
    name: Mapped[str] = mapped_column(String(100))

    recipe: Mapped[Recipe] = relationship(back_populates="input_product_rows")


class RecipeIngredientRow(Base):
    __tablename__ = "recipe_ingredients"

    recipe_id: Mapped[int] = mapped_column(
        ForeignKey("recipes.id", ondelete="CASCADE"), primary_key=True
    )
    position: Mapped[int] = mapped_column(Integer, primary_key=True)
    name: Mapped[str] = mapped_column(String(100))
    quantity: Mapped[str | None] = mapped_column(String(40), nullable=True)

    recipe: Mapped[Recipe] = relationship(back_populates="ingredient_rows")


class RecipeStepRow(Base):
    __tablename__ = "recipe_steps"

    recipe_id: Mapped[int] = mapped_column(
        ForeignKey("recipes.id", ondelete="CASCADE"), primary_key=True
    )
    position: Mapped[int] = mapped_column(Integer, primary_key=True)
    instruction: Mapped[str] = mapped_column(String(500))
    duration_minutes: Mapped[int | None] = mapped_column(Integer, nullable=True)

    recipe: Mapped[Recipe] = relationship(back_populates="step_rows")


class RecipeMissingProduct(Base):
    __tablename__ = "recipe_missing_products"

    recipe_id: Mapped[int] = mapped_column(
        ForeignKey("recipes.id", ondelete="CASCADE"), primary_key=True
    )
    position: Mapped[int] = mapped_column(Integer, primary_key=True)
    name: Mapped[str] = mapped_column(String(100))

    recipe: Mapped[Recipe] = relationship(back_populates="missing_product_rows")


class RecipeRating(Base):
    __tablename__ = "recipe_ratings"
    __table_args__ = (UniqueConstraint("user_id", "recipe_id"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    recipe_id: Mapped[int] = mapped_column(ForeignKey("recipes.id", ondelete="CASCADE"), index=True)
    suitable: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    liked: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    taste_score: Mapped[int | None] = mapped_column(Integer, nullable=True)
    clarity_score: Mapped[int | None] = mapped_column(Integer, nullable=True)
    review: Mapped[str | None] = mapped_column(String(1000), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)

    recipe: Mapped[Recipe] = relationship(back_populates="rating")


class UsageEvent(Base):
    __tablename__ = "usage_events"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    event_type: Mapped[str] = mapped_column(String(30), index=True)
    occurred_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now, index=True)

    user: Mapped[User] = relationship(back_populates="usage_events")


class RecipeNutritionSettings(Base):
    """Уточнения расчёта принадлежат конкретному рецепту, а не внешней модели."""
    __tablename__ = "recipe_nutrition_settings"
    __table_args__ = (
        CheckConstraint("servings >= 1 AND servings <= 20", name="ck_nutrition_servings"),
        CheckConstraint("kcal_per_serving >= 0", name="ck_nutrition_kcal"),
        CheckConstraint("protein_per_serving BETWEEN 0 AND 400000", name="ck_nutrition_protein"),
        CheckConstraint("fat_per_serving BETWEEN 0 AND 400000", name="ck_nutrition_fat"),
        CheckConstraint("carbs_per_serving BETWEEN 0 AND 400000", name="ck_nutrition_carbs"),
        CheckConstraint(
            "(protein_per_serving IS NULL AND fat_per_serving IS NULL AND carbs_per_serving IS NULL) OR "
            "(kcal_per_serving IS NOT NULL AND protein_per_serving IS NOT NULL AND "
            "fat_per_serving IS NOT NULL AND carbs_per_serving IS NOT NULL)",
            name="ck_nutrition_macros_complete",
        ),
    )

    recipe_id: Mapped[int] = mapped_column(ForeignKey("recipes.id", ondelete="CASCADE"), primary_key=True)
    servings: Mapped[int] = mapped_column(Integer)
    kcal_per_serving: Mapped[float | None] = mapped_column(Float, nullable=True)
    protein_per_serving: Mapped[float | None] = mapped_column(Float, nullable=True)
    fat_per_serving: Mapped[float | None] = mapped_column(Float, nullable=True)
    carbs_per_serving: Mapped[float | None] = mapped_column(Float, nullable=True)
    recipe: Mapped[Recipe] = relationship(back_populates="nutrition_settings")
    items: Mapped[list["RecipeNutritionItem"]] = relationship(
        back_populates="settings", cascade="all, delete-orphan", order_by="RecipeNutritionItem.position",
    )


class RecipeNutritionItem(Base):
    """Снимок источника сохраняет расчёт после истечения кеша этикеток."""
    __tablename__ = "recipe_nutrition_items"
    __table_args__ = (
        ForeignKeyConstraint(["recipe_id", "position"], ["recipe_ingredients.recipe_id", "recipe_ingredients.position"], ondelete="CASCADE"),
        CheckConstraint("position >= 0", name="ck_nutrition_position"),
        CheckConstraint("grams IS NULL OR (grams > 0 AND grams <= 10000)", name="ck_nutrition_grams"),
    )

    recipe_id: Mapped[int] = mapped_column(ForeignKey("recipe_nutrition_settings.recipe_id", ondelete="CASCADE"), primary_key=True)
    position: Mapped[int] = mapped_column(Integer, primary_key=True)
    food_id: Mapped[str | None] = mapped_column(String(40), nullable=True)
    grams: Mapped[float | None] = mapped_column(Float, nullable=True)
    product_name: Mapped[str | None] = mapped_column(String(200), nullable=True)
    kcal: Mapped[float | None] = mapped_column(Float, nullable=True)
    protein: Mapped[float | None] = mapped_column(Float, nullable=True)
    fat: Mapped[float | None] = mapped_column(Float, nullable=True)
    carbs: Mapped[float | None] = mapped_column(Float, nullable=True)
    source: Mapped[str | None] = mapped_column(String(200), nullable=True)
    source_url: Mapped[str | None] = mapped_column(String(500), nullable=True)
    kind: Mapped[str | None] = mapped_column(String(20), nullable=True)
    settings: Mapped[RecipeNutritionSettings] = relationship(back_populates="items")
    # recipe_id задаёт связь с настройками; позиция связывает строку с ингредиентом.
    # Зависимость нужна также для удаления снимка до удаления ингредиента в ORM.
    ingredient: Mapped[RecipeIngredientRow] = relationship(
        foreign_keys=[position],
        primaryjoin="and_(RecipeNutritionItem.recipe_id == RecipeIngredientRow.recipe_id, RecipeNutritionItem.position == RecipeIngredientRow.position)",
    )


class GenerationDiagnostic(Base):
    """Короткий закрытый журнал исходного DTO; не является агрегатом или историей рецептов."""
    __tablename__ = "generation_diagnostics"
    __table_args__ = (
        Index("ix_generation_diagnostics_occurred_id", "occurred_at", "id"),
        Index("ix_generation_diagnostics_user_occurred", "user_id", "occurred_at"),
        Index("ix_generation_diagnostics_request_id", "request_id"),
        CheckConstraint("duration_ms IS NULL OR duration_ms >= 0", name="ck_diagnostic_duration"),
        CheckConstraint("provider_http_status IS NULL OR provider_http_status BETWEEN 100 AND 599", name="ck_diagnostic_http"),
        CheckConstraint("length(input_json) <= 16384", name="ck_diagnostic_input_size"),
    )
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), nullable=True)
    occurred_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)
    request_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    operation: Mapped[str] = mapped_column(String(20))
    mode: Mapped[str] = mapped_column(String(20))
    provider: Mapped[str] = mapped_column(String(12))
    outcome: Mapped[str] = mapped_column(String(24))
    stage: Mapped[str] = mapped_column(String(24))
    reason_code: Mapped[str] = mapped_column(String(40))
    duration_ms: Mapped[float | None] = mapped_column(Float, nullable=True)
    provider_http_status: Mapped[int | None] = mapped_column(Integer, nullable=True)
    app_version: Mapped[str | None] = mapped_column(String(80), nullable=True)
    input_json: Mapped[str] = mapped_column(String(16384))


class FeedbackReport(Base):
    """Явно отправленное обращение; вводные сохраняются только при приложении клиентом."""
    __tablename__ = "feedback_reports"
    __table_args__ = (
        Index("ix_feedback_reports_created_id", "created_at", "id"),
        Index("ix_feedback_reports_user_created", "user_id", "created_at"),
        Index("ix_feedback_reports_request_id", "request_id"),
        CheckConstraint("kind IN ('feedback', 'problem')", name="ck_feedback_kind"),
        CheckConstraint("processing_status IN ('new', 'in_progress', 'closed')", name="ck_feedback_processing_status"),
        CheckConstraint("length(comment) BETWEEN 1 AND 2000", name="ck_feedback_comment_size"),
        CheckConstraint("http_status IS NULL OR http_status BETWEEN 100 AND 599", name="ck_feedback_http"),
        CheckConstraint("input_json IS NULL OR length(input_json) <= 16384", name="ck_feedback_input_size"),
    )
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)
    kind: Mapped[str] = mapped_column(String(12))
    processing_status: Mapped[str] = mapped_column(String(16), default="new", server_default="new")
    processing_updated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    comment: Mapped[str] = mapped_column(String(2000))
    request_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    error_code: Mapped[str | None] = mapped_column(String(64), nullable=True)
    http_status: Mapped[int | None] = mapped_column(Integer, nullable=True)
    client_occurred_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    input_json: Mapped[str | None] = mapped_column(String(16384), nullable=True)

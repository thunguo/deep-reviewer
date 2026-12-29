"""Daily/monthly LLM cost budget guardrails and community Contributor daily quota checks."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from reviewer_core.persistence import (
    InstanceConfig,
    Repository,
    RepoSkillProfile,
    ReviewRun,
    User,
    UserRole,
)


@dataclass(slots=True)
class BudgetSnapshot:
    daily_spent_usd: float
    monthly_spent_usd: float
    daily_budget_usd: float | None
    monthly_budget_usd: float | None
    alert_ratio: float
    daily_alert: bool
    monthly_alert: bool
    daily_exceeded: bool
    monthly_exceeded: bool

    @property
    def alert_triggered(self) -> bool:
        return self.daily_alert or self.monthly_alert

    @property
    def exceeded(self) -> bool:
        return self.daily_exceeded or self.monthly_exceeded

    def to_dict(self) -> dict[str, object]:
        return {
            "daily_spent_usd": round(self.daily_spent_usd, 4),
            "monthly_spent_usd": round(self.monthly_spent_usd, 4),
            "daily_budget_usd": self.daily_budget_usd,
            "monthly_budget_usd": self.monthly_budget_usd,
            "alert_ratio": self.alert_ratio,
            "daily_alert": self.daily_alert,
            "monthly_alert": self.monthly_alert,
            "daily_exceeded": self.daily_exceeded,
            "monthly_exceeded": self.monthly_exceeded,
            "alert_triggered": self.alert_triggered,
            "exceeded": self.exceeded,
        }


async def evaluate_instance_budget(
    session: AsyncSession,
    instance_cfg: InstanceConfig | None,
    *,
    now: datetime | None = None,
) -> BudgetSnapshot:
    """Calculate UTC daily & monthly USD spend from persisted ReviewRun + RepoSkillProfile costs."""
    ts = now or datetime.now(UTC)
    day_start = ts.replace(hour=0, minute=0, second=0, microsecond=0)
    month_start = day_start.replace(day=1)

    daily_runs = float(
        (
            await session.execute(
                select(func.coalesce(func.sum(ReviewRun.estimated_cost_usd), 0.0)).where(
                    ReviewRun.created_at >= day_start
                )
            )
        ).scalar_one()
        or 0.0
    )
    monthly_runs = float(
        (
            await session.execute(
                select(func.coalesce(func.sum(ReviewRun.estimated_cost_usd), 0.0)).where(
                    ReviewRun.created_at >= month_start
                )
            )
        ).scalar_one()
        or 0.0
    )
    daily_boot = float(
        (
            await session.execute(
                select(func.coalesce(func.sum(RepoSkillProfile.bootstrap_cost_usd), 0.0)).where(
                    RepoSkillProfile.bootstrapped_at.is_not(None),
                    RepoSkillProfile.bootstrapped_at >= day_start,
                )
            )
        ).scalar_one()
        or 0.0
    )
    monthly_boot = float(
        (
            await session.execute(
                select(func.coalesce(func.sum(RepoSkillProfile.bootstrap_cost_usd), 0.0)).where(
                    RepoSkillProfile.bootstrapped_at.is_not(None),
                    RepoSkillProfile.bootstrapped_at >= month_start,
                )
            )
        ).scalar_one()
        or 0.0
    )

    daily_spent = daily_runs + daily_boot
    monthly_spent = monthly_runs + monthly_boot
    daily_cap = instance_cfg.daily_budget_usd if instance_cfg else None
    monthly_cap = instance_cfg.monthly_budget_usd if instance_cfg else None
    alert_ratio = float(instance_cfg.budget_alert_ratio if instance_cfg else 0.8)

    daily_exceeded = bool(daily_cap is not None and daily_cap > 0 and daily_spent >= daily_cap)
    monthly_exceeded = bool(
        monthly_cap is not None and monthly_cap > 0 and monthly_spent >= monthly_cap
    )
    daily_alert = bool(
        daily_cap is not None and daily_cap > 0 and daily_spent >= daily_cap * alert_ratio
    )
    monthly_alert = bool(
        monthly_cap is not None and monthly_cap > 0 and monthly_spent >= monthly_cap * alert_ratio
    )

    return BudgetSnapshot(
        daily_spent_usd=daily_spent,
        monthly_spent_usd=monthly_spent,
        daily_budget_usd=daily_cap,
        monthly_budget_usd=monthly_cap,
        alert_ratio=alert_ratio,
        daily_alert=daily_alert,
        monthly_alert=monthly_alert,
        daily_exceeded=daily_exceeded,
        monthly_exceeded=monthly_exceeded,
    )


def resolve_effective_repo_role(user: User, repo: Repository) -> str:
    """Resolve effective role for `user` on `repo`: admin override > GitHub repo write permission > user.role."""
    if user.role == UserRole.ADMIN.value or user.is_local_solo_owner:
        return UserRole.ADMIN.value
    if user.role_override in {
        UserRole.ADMIN.value,
        UserRole.MAINTAINER.value,
        UserRole.CONTRIBUTOR.value,
    }:
        return user.role_override

    perms = user.github_repo_permissions_json or {}
    repo_perm = str(perms.get(repo.full_name, "")).strip().lower()
    if repo_perm in {"admin", "maintain", "write"}:
        return UserRole.MAINTAINER.value
    if user.role == UserRole.MAINTAINER.value:
        return UserRole.MAINTAINER.value
    return UserRole.CONTRIBUTOR.value


async def check_contributor_daily_quota(
    session: AsyncSession,
    *,
    user: User,
    repo: Repository,
    instance_cfg: InstanceConfig | None,
    now: datetime | None = None,
) -> tuple[bool, int, int]:
    """Return `(allowed, used_today, limit)` for community contributor review trigger rate limiting."""
    effective_role = resolve_effective_repo_role(user, repo)
    if effective_role in {UserRole.ADMIN.value, UserRole.MAINTAINER.value}:
        return True, 0, 0

    limit = (
        repo.contributor_daily_limit
        if repo.contributor_daily_limit is not None
        else (instance_cfg.contributor_daily_review_limit if instance_cfg else 3)
    )
    if limit <= 0:
        return True, 0, 0

    ts = now or datetime.now(UTC)
    day_start = ts.replace(hour=0, minute=0, second=0, microsecond=0)
    used = int(
        (
            await session.execute(
                select(func.count())
                .select_from(ReviewRun)
                .where(
                    ReviewRun.triggered_by_user_id == user.id,
                    ReviewRun.created_at >= day_start,
                )
            )
        ).scalar_one()
        or 0
    )
    return used < limit, used, limit

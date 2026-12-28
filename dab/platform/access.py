"""Access to the legacy private workspace, independent of HTTP and storage."""

from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class ProjectContext:
    """One request's authenticated principal and deployment restrictions.

    No project selection or sharing yet. The evaluation workspace is private
    to the administrator. The training queue retains its original owner keys.
    """

    username: str
    admin: bool
    training_only: bool

    def __post_init__(self):
        if not self.username:
            raise ValueError('请先登录。')

    @property
    def full_access(self) -> bool:
        return self.admin and not self.training_only

    @property
    def training_scope(self) -> str:
        # The queue interprets an empty owner as an administrator wildcard.
        return '' if self.admin else self.username

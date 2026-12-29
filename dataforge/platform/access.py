"""Access to the legacy private workspace, independent of HTTP and storage."""

from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class ProjectContext:
    """One request's authenticated principal and deployment restrictions.

    Team permissions are resolved separately for each operation. The legacy
    evaluation workspace remains private and the queue keeps its original owner keys.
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

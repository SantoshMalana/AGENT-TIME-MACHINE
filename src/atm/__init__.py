"""Agent Time Machine: record, replay, fork and diff Strands agent runs."""

__version__ = "0.1.0"

__all__ = ["ForkSpec", "ReplayDivergence", "RunStore", "TimeMachine", "__version__"]


def __getattr__(name: str):
    # Lazy imports: the AWS Lambdas import atm.diff / atm.aws without needing strands installed.
    if name in ("TimeMachine", "ForkSpec", "ReplayDivergence", "RefreshUnchanged"):
        from . import timemachine

        return getattr(timemachine, name)
    if name == "RunStore":
        from .store import RunStore

        return RunStore
    raise AttributeError(f"module 'atm' has no attribute {name!r}")

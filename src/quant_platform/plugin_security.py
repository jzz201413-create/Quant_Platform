"""Local plugin tool errors must not disclose arbitrary file paths or raw rows."""
from functools import wraps
import logging
log=logging.getLogger(__name__)

def guard_tool(enabled=True):
    def decorate(func):
        if not enabled:return func
        @wraps(func)
        def guarded(*args,**kwargs):
            try:return func(*args,**kwargs)
            except (KeyError,FileNotFoundError):raise ValueError("Unknown dataset, profile, run, or unavailable stage.") from None
            except FileExistsError:raise ValueError("Identifier already exists; inspect it or choose another ID.") from None
            except RuntimeError:raise ValueError("An operation is active or unavailable. Check workflow status.") from None
            except (ValueError,TypeError):raise ValueError("Request did not pass schema, bounds, provenance or integrity checks. Inspect the dataset schema and status; inspect existing drafts before retrying.") from None
            except Exception:
                log.exception("Local plugin operation failed: %s",func.__name__)
                raise ValueError("Local operation failed; check local service logs.") from None
        return guarded
    return decorate

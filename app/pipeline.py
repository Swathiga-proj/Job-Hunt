"""The daily job. Run with:  python -m app.pipeline

fetch (last 5 days) -> dedupe against DB -> LLM score -> save matches -> Discord digest.
Applying happens later, from the review UI, after you approve.
"""
import logging
import re

from . import config, matcher, notify, sources
from .db import Job, Session, init_db
from google.api_core.exceptions import NotFound, Unauthenticated, PermissionDenied

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(message)s")
log = logging.getLogger("pipeline")

OK_LOCATION = {"global_remote"}
OK_TIMEZONE = {"good_for_ist", "possible_async", "unclear"}  # allow unclear; block bad_for_ist


def _is_match(r: dict) -> bool:
    """Score + should_apply + global location + IST-friendly timezone."""
    if r.get("score", 0) < config.MIN_SCORE:
        return False
    if not r.get("should_apply"):
        return False
    if r.get("location_fit", "unclear") not in OK_LOCATION:
        return False
    if r.get("timezone_fit", "unclear") not in OK_TIMEZONE:
        return False
    return True


def _target_role_ok(title: str, profile: dict) -> bool:
    """Match role families with word boundaries, not substrings such as AI in advisor."""
    roles = profile.get("target_roles", [])
    if not roles:
        return True
    text = re.sub(r"[-_/]+", " ", title.lower())
    words = set(re.findall(r"[a-z0-9]+", text))
    excluded = profile.get("exclude_title_keywords", [])
    if any(re.search(r"\b" + re.escape(term) + r"\b", text, re.I) for term in excluded):
        return False
    engineering = bool(words & {"engineer", "engineering", "developer", "architect", "scientist", "researcher", "specialist"})
    for role in roles:
        target = set(re.findall(r"[a-z0-9]+", role.lower()))
        if target & {"backend", "python", "fastapi"}:
            if engineering and (words & {"backend", "python", "fastapi"} or "back end" in text):
                return True
        elif target & {"ai", "rag", "llm", "ml"} or "machine learning" in role.lower():
            if engineering and (words & {"ai", "rag", "llm", "ml"} or "machine learning" in text or "artificial intelligence" in text):
                return True
        elif target & {"ios", "swift", "swiftui"}:
            if engineering and words & {"ios", "swift", "swiftui"}:
                return True
        else:
            meaningful = target - {"senior", "junior", "lead", "staff", "principal"}
            if meaningful and meaningful <= words:
                return True
    return False


def run(companies_only: bool = False) -> None:
    init_db()
    only = {"company_boards"} if companies_only else None  # the extra "watch my companies" run
    listings = sources.fetch_all(config.PROFILE, only)
    log.info("fetched %d listings from last %d days", len(listings), config.LOOKBACK_DAYS)

    with Session() as s:
        added = 0
        for j in listings:
            if s.get(Job, j["id"]) is None:
                s.add(Job(**j, status="new"))
                added += 1
        s.commit()
        log.info("%d are new (not seen before)", added)

        todo = (
            s.query(Job)
            .filter(Job.status == "new")
            .order_by(Job.posted_at.desc())
            .all()
        )
        matched = []
        scored = 0
        service_error = None
        attempts = 0
        for job in todo:
            if not _target_role_ok(job.title, config.PROFILE):
                job.status = "skipped"
                job.score = None
                job.reasons = "Skipped before AI scoring: title does not match target roles or is excluded."
                s.commit()
                log.info("skip before scoring: %s (target role mismatch/excluded)", job.title[:100])
                continue
            if not sources.location_ok({"location": job.location, "title": job.title,
                                        "description": job.description}):
                job.status = "skipped"
                job.score = None
                job.reasons = "Skipped before AI scoring: location is restricted outside India."
                s.commit()
                log.info("skip before scoring: %s (location restriction)", job.title[:100])
                continue
            if attempts >= config.MAX_SCORE_PER_RUN:
                break
            attempts += 1
            try:
                r = matcher.score(job)
            except (NotFound, Unauthenticated, PermissionDenied) as exc:
                raise RuntimeError(
                    f"Scoring unavailable for model {matcher.MATCH_MODEL}; check the model and API credentials."
                ) from exc
            except matcher.TRANSIENT_ERRORS as exc:
                service_error = exc
                log.warning("Gemini remains unavailable after retries; stopping scoring. "
                            "Unscored jobs remain queued for the next run.")
                break
            except Exception:
                log.exception("scoring failed for %s", job.id)
                continue  # stays "new", retried tomorrow

            scored += 1
            job.score = r.get("score", 0)
            job.reasons = r.get("reasons", "")
            job.red_flags = r.get("red_flags", "")
            # Optional: persist if columns exist on Job
            if hasattr(job, "location_fit"):
                job.location_fit = r.get("location_fit", "")
            if hasattr(job, "timezone_fit"):
                job.timezone_fit = r.get("timezone_fit", "")

            ok = _is_match(r)
            job.status = "matched" if ok else "skipped"
            if ok:
                matched.append(job)
            else:
                log.info(
                    "skip %s | score=%s loc=%s tz=%s apply=%s",
                    job.title[:50],
                    r.get("score"),
                    r.get("location_fit"),
                    r.get("timezone_fit"),
                    r.get("should_apply"),
                )
            s.commit()

        log.info(
            "scored %d, %d matched (score >= %d, global + IST-friendly)",
            scored,
            len(matched),
            config.MIN_SCORE,
        )

        try:
            if matched or service_error is None:
                notify.send_digest(matched, scored)
        except Exception:
            log.exception("discord digest failed")
        if service_error is not None:
            raise RuntimeError(
                "Gemini unavailable after retry/quota handling; unscored jobs remain queued. "
                f"Successfully scored {scored} jobs before stopping. Retry the pipeline later."
            ) from service_error


if __name__ == "__main__":
    import sys

    try:
        run(companies_only="--companies-only" in sys.argv)
    except Exception as e:
        try:
            notify.send_text(f"Job run FAILED: {e}")
        finally:
            raise
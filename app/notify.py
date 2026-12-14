"""Discord notifications via an incoming webhook (no bot, no server to host).

Discord limits: 10 embeds per message, 4096 chars per embed description, 2000 per message.
"""
import logging
import time

import httpx

from . import config
from .db import Job

log = logging.getLogger("notify")


def _post(payload: dict) -> None:
    if not config.DISCORD_WEBHOOK_URL:
        log.info("DISCORD_WEBHOOK_URL not set, skipping: %s", str(payload)[:120])
        return
    for _ in range(3):
        r = httpx.post(config.DISCORD_WEBHOOK_URL, json=payload, timeout=20)
        if r.status_code == 429:  # rate limited: wait as Discord asks, then retry
            time.sleep(float(r.json().get("retry_after", 1)) + 0.2)
            continue
        r.raise_for_status()
        return


def send_text(text: str) -> None:
    _post({"content": text[:1900]})


def send_digest(jobs: list[Job], scanned: int) -> None:
    """Sent after every daily run, even with zero matches, so silence means 'it did not run'."""
    link = f" Review: {config.REVIEW_URL}" if config.REVIEW_URL else ""
    head = f"**Job run done.** Scored {scanned} new listings, **{len(jobs)} matches**.{link}"
    ordered = sorted(jobs, key=lambda j: -(j.score or 0))
    if not ordered:
        _post({"content": head})
        return
    for i in range(0, len(ordered), 10):
        embeds = [{
            "title": f"{int(j.score)} · {j.title} at {j.company}"[:256],
            "url": j.url,
            "description": (j.reasons + (f"\n⚠️ {j.red_flags}" if j.red_flags else ""))[:1000],
            "color": 0x2ECC71 if (j.score or 0) >= 85 else 0xF1C40F,
            "footer": {"text": f"{j.location} · posted {j.posted_at:%d %b}"},
        } for j in ordered[i:i + 10]]
        payload = {"embeds": embeds}
        if i == 0:
            payload["content"] = head
        _post(payload)


def send_apply_pack(job: Job) -> None:
    """After you approve: cover letter + apply link, ready to paste from your phone."""
    payload = {"content": f"**Ready to apply: {job.title} at {job.company}**\n{job.url}"}
    if job.cover_letter:
        payload["embeds"] = [{"title": "Cover letter", "description": job.cover_letter[:4000]}]
    _post(payload)

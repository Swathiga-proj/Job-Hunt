"""Step 3 - human review. Nothing happens until you approve a job here.

Flow:  matched --[Review & draft]--> drafted --[edit letter, Approve]--> manual_pending (Discord pack) --> applied
"""
import html
import io
import secrets
from contextlib import asynccontextmanager

from fastapi import Depends, FastAPI, File, Form, HTTPException, UploadFile
from fastapi.responses import HTMLResponse, RedirectResponse, Response
from fastapi.security import HTTPBasic, HTTPBasicCredentials

from . import config, matcher, notify
from .db import Company, Job, Session, init_db
from .import_companies import import_xlsx, make_template


@asynccontextmanager
async def lifespan(_):
    init_db()
    yield


app = FastAPI(lifespan=lifespan)
security = HTTPBasic()
esc = html.escape

CSS = """body{font:15px/1.5 system-ui,sans-serif;max-width:860px;margin:2rem auto;padding:0 1rem;color:#222}
.card{border:1px solid #ddd;border-radius:10px;padding:1rem;margin:.8rem 0}
.score{font-weight:700;background:#e7f5ec;color:#116432;border-radius:6px;padding:2px 8px}
.flag{color:#a14a00}.muted{color:#666}button,.btn{padding:.4rem .9rem;border-radius:6px;border:1px solid #bbb;
background:#fafafa;cursor:pointer;text-decoration:none;color:#222;font-size:14px}.go{background:#116432;color:#fff;border-color:#116432}
textarea{width:100%;height:260px;font:14px/1.5 system-ui}nav a{margin-right:1rem}table{border-collapse:collapse;width:100%}
td,th{border-bottom:1px solid #eee;padding:.4rem;text-align:left;font-size:14px}"""


def page(body: str) -> HTMLResponse:
    return HTMLResponse(
        f"<!doctype html><meta name=viewport content='width=device-width,initial-scale=1'>"
        f"<title>Job review</title><style>{CSS}</style>"
        f"<nav><a href='/'>Review queue</a><a href='/companies'>Target companies</a></nav>{body}")


def auth(c: HTTPBasicCredentials = Depends(security)) -> None:
    if not config.REVIEW_PASSWORD:
        raise HTTPException(503, "REVIEW_PASSWORD is not set")
    ok = (secrets.compare_digest(c.username.encode(), config.REVIEW_USER.encode())
          and secrets.compare_digest(c.password.encode(), config.REVIEW_PASSWORD.encode()))
    if not ok:
        raise HTTPException(401, headers={"WWW-Authenticate": "Basic"})


def _get(s, job_id: str) -> Job:
    job = s.get(Job, job_id)
    if not job:
        raise HTTPException(404)
    return job


def _card(j: Job) -> str:
    flags = f"<div class=flag>Watch out: {esc(j.red_flags)}</div>" if j.red_flags else ""
    return (f"<div class=card><span class=score>{int(j.score or 0)}</span> "
            f"<b><a href='/job/{j.id}'>{esc(j.title)}</a></b> at {esc(j.company)} "
            f"<span class=muted>({esc(j.location)}, {j.posted_at:%d %b})</span>"
            f"<p>{esc(j.reasons)}</p>{flags}"
            f"<form method=post action='/job/{j.id}/reject' style='display:inline'>"
            f"<a class='btn go' href='/job/{j.id}'>Review</a> <button>Reject</button></form></div>")


@app.get("/healthz")
def healthz():
    return {"ok": True}


@app.get("/", response_class=HTMLResponse, dependencies=[Depends(auth)])
def index():
    with Session() as s:
        queue = s.query(Job).filter(Job.status.in_(["matched", "drafted"])).order_by(Job.score.desc()).all()
        manual = s.query(Job).filter(Job.status == "manual_pending").all()
        done = s.query(Job).filter(Job.status.in_(["applied", "failed"])).order_by(Job.applied_at.desc()).limit(15).all()
    body = f"<h2>To review ({len(queue)})</h2>" + ("".join(_card(j) for j in queue) or "<p class=muted>Nothing waiting.</p>")
    if manual:
        body += "<h2>Finish applying on the company site</h2>" + "".join(
            f"<div class=card><a href='/job/{j.id}'>{esc(j.title)}</a> at {esc(j.company)}</div>" for j in manual)
    if done:
        body += "<h2>Recent</h2><table>" + "".join(
            f"<tr><td>{esc(j.status)}</td><td>{esc(j.title)} at {esc(j.company)}</td><td class=muted>{esc(j.note)}</td></tr>"
            for j in done) + "</table>"
    return page(body)


@app.get("/job/{job_id}", response_class=HTMLResponse, dependencies=[Depends(auth)])
def job_page(job_id: str):
    with Session() as s:
        j = _get(s, job_id)
        head = (f"<h2>{esc(j.title)}</h2><p>{esc(j.company)} · {esc(j.location)} · "
                f"<span class=score>{int(j.score or 0)}</span> · <a href='{esc(j.url)}' target=_blank>Original listing</a></p>"
                f"<p>{esc(j.reasons)}</p>" + (f"<p class=flag>{esc(j.red_flags)}</p>" if j.red_flags else "")
                + f"<details><summary>Job description</summary><p>{esc(j.description[:4000])}</p></details>")
        head += ("<details><summary>Fill application in local browser</summary>"
                 "<p>Run this on your computer. It fills supported fields and uploads your resume, "
                 "then stops for review. It never submits.</p>"
                 f"<pre>python -m app.apply_browser --job-id {esc(j.id)}</pre></details>")
        if j.status == "manual_pending":
            return page(head + f"<h3>Cover letter</h3><pre style='white-space:pre-wrap'>{esc(j.cover_letter)}</pre>"
                        f"<p><a class='btn go' href='{esc(j.url)}' target=_blank>Open apply page</a></p>"
                        f"<form method=post action='/job/{j.id}/applied'><button>I applied</button></form>")
        if j.status in ("applied", "failed"):
            return page(head + f"<p><b>{esc(j.status)}</b>: {esc(j.note)}</p>")
        if not j.cover_letter:
            return page(head + f"<form method=post action='/job/{j.id}/draft'><button>Draft cover letter (optional)</button></form>"
                        f"<form method=post action='/job/{j.id}/send'><button class='btn go'>Continue without cover letter</button></form>")
        label = "Approve: send apply pack to Discord"
        dry = ""
        return page(head + f"<h3>Cover letter (edit freely)</h3><form method=post action='/job/{j.id}/send'>"
                    f"<textarea name=cover_letter>{esc(j.cover_letter)}</textarea><p>"
                    f"<button class='btn go'>{label}</button>{dry}</p></form>"
                    f"<form method=post action='/job/{j.id}/reject'><button>Reject</button></form>")


@app.post("/job/{job_id}/draft", dependencies=[Depends(auth)])
def draft(job_id: str):
    with Session() as s:
        j = _get(s, job_id)
        j.cover_letter = matcher.draft_cover_letter(j)
        j.status = "drafted"
        s.commit()
    return RedirectResponse(f"/job/{job_id}", 303)


@app.post("/job/{job_id}/send", dependencies=[Depends(auth)])
def send(job_id: str, cover_letter: str = Form("")):
    with Session() as s:
        j = _get(s, job_id)
        if j.status in ("applied", "manual_pending"):  # double-click protection
            return RedirectResponse(f"/job/{job_id}", 303)
        j.cover_letter, j.status, j.note = cover_letter, "manual_pending", "Apply pack sent to Discord."
        try:
            notify.send_apply_pack(j)
        except Exception as e:
            j.note = f"Discord post failed: {e}"
        s.commit()
    return RedirectResponse(f"/job/{job_id}" if j.status != "applied" else "/", 303)


@app.post("/job/{job_id}/reject", dependencies=[Depends(auth)])
def reject(job_id: str):
    with Session() as s:
        _get(s, job_id).status = "rejected"
        s.commit()
    return RedirectResponse("/", 303)


@app.post("/job/{job_id}/applied", dependencies=[Depends(auth)])
def mark_applied(job_id: str):
    import datetime as dt

    with Session() as s:
        j = _get(s, job_id)
        j.status, j.applied_at, j.note = "applied", dt.datetime.utcnow(), "Applied manually."
        s.commit()
    return RedirectResponse("/", 303)


# ---- target companies (xlsx import) ----
@app.get("/companies", response_class=HTMLResponse, dependencies=[Depends(auth)])
def companies(msg: str = ""):
    with Session() as s:
        rows = s.query(Company).order_by(Company.name).all()
    kind = {"generic": "any page (scraped)"}

    def row(c: Company) -> str:
        link = f"<a href='{esc(c.careers_url)}' target=_blank>open</a>" if c.careers_url.startswith("http") else ""
        checked = f"{c.last_checked:%d %b %H:%M}" if c.last_checked else "-"
        return (f"<tr><td>{esc(c.name)}</td><td>{esc(kind.get(c.ats, c.ats) or 'to be found')}</td>"
                f"<td>{esc(c.discovered_via or 'xlsx')}</td><td>{link}</td><td class=muted>{checked}</td>"
                f"<td class=flag>{esc(c.last_error)}</td></tr>")

    return page(
        f"<h2>Target companies ({len(rows)})</h2>{f'<p><b>{esc(msg)}</b></p>' if msg else ''}"
        "<form method=post action='/companies/import' enctype='multipart/form-data'>"
        "<input type=file name=file accept='.xlsx' required> <button class='btn go'>Import xlsx</button> "
        "<a href='/companies/template.xlsx'>Download template</a></form>"
        "<p class=muted>Leave Careers URL blank and the app finds the careers page on the next run. "
        "Check the 'Found via' column and fix any wrong guess by putting the right link in the xlsx.</p>"
        "<table><tr><th>Company</th><th>Board type</th><th>Found via</th><th>Page</th><th>Last checked</th>"
        f"<th>Error</th></tr>{''.join(row(c) for c in rows)}</table>")


@app.post("/companies/import", dependencies=[Depends(auth)])
async def companies_import(file: UploadFile = File(...)):
    try:
        r = import_xlsx(io.BytesIO(await file.read()))
    except Exception as e:
        return RedirectResponse(f"/companies?msg=Import failed: {e}", 303)
    msg = f"Added {r['added']}, updated {r['updated']}."
    if r["to_discover"]:
        msg += (f" {len(r['to_discover'])} have no link, so the app will look for their careers pages on the "
                f"next run: {', '.join(r['to_discover'][:8])}.")
    return RedirectResponse(f"/companies?msg={msg}", 303)


@app.get("/companies/template.xlsx", dependencies=[Depends(auth)])
def template():
    buf = io.BytesIO()
    make_template(buf)
    return Response(buf.getvalue(), media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                    headers={"Content-Disposition": "attachment; filename=target_companies.xlsx"})

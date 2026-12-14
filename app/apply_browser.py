"""Local visible-browser application helper. Never submits an application.

python -m app.apply_browser --job-id ID
python -m app.apply_browser --url https://company.example/jobs/role
"""
import argparse
import re
from pathlib import Path
from urllib.parse import urlparse

from . import config


def contact_values():
    contact = dict(config.PROFILE.get('application_contact', {}))
    # Only use facts already supplied in the resume/profile.
    email = re.search(r'[\w.+-]+@[\w.-]+\.[A-Za-z]{2,}', config.RESUME_TEXT)
    heading = re.search(r'^#\s+(.+)$', config.RESUME_TEXT, re.M)
    if email:
        contact.setdefault('email', email.group())
    if heading:
        contact.setdefault('full_name', heading.group(1).strip())
    return contact


FIELD_LABELS = {
    'full_name': r'^(?:full name|your name|name)\s*\*?$',
    'first_name': r'^first name\s*\*?$',
    'last_name': r'^(?:last name|surname|family name)\s*\*?$',
    'email': r'^(?:email|email address|your email)\s*\*?$',
    'phone': r'^(?:phone|phone number|mobile number)\s*\*?$',
    'linkedin': r'^(?:linkedin|linkedin profile|linkedin url)\s*\*?$',
    'website': r'^(?:website|personal website|portfolio|portfolio url)\s*\*?$',
}


def fill_form(scope, contact, resume_path):
    """Fill only visible, empty, unambiguous fields. No clicks or submission."""
    filled = []
    for key, pattern in FIELD_LABELS.items():
        value = contact.get(key)
        if not value:
            continue
        fields = scope.get_by_label(re.compile(pattern, re.I))
        if fields.count() != 1:
            continue
        field = fields.first
        try:
            if field.is_visible() and field.is_editable() and not field.input_value():
                field.fill(value)
                filled.append(key)
        except Exception:
            continue
    # Never put the resume in cover-letter, photo, or other attachment fields.
    files = scope.locator('input[type="file"]')
    for index in range(files.count()):
        field = files.nth(index)
        metadata = field.evaluate('''el => {
            const labels = Array.from(el.labels || []).map(x => x.textContent).join(' ');
            return [labels, el.getAttribute('aria-label'), el.name, el.id].join(' ');
        }''')
        if re.search(r'cover|photo|letter|additional|other', metadata, re.I):
            continue
        if re.search(r'\bresume\b|\bcv\b', metadata, re.I):
            field.set_input_files(str(resume_path))
            filled.append('resume upload')
            break
    return filled


def run(url, resume_path):
    from playwright.sync_api import sync_playwright
    if urlparse(url).scheme not in ('https', 'http') or not urlparse(url).hostname:
        raise ValueError('An HTTP(S) application URL is required.')
    resume = Path(resume_path).expanduser().resolve()
    if not resume.is_file() or resume.suffix.lower() not in ('.pdf', '.docx'):
        raise ValueError('Set APPLICATION_RESUME_PATH to an existing resume PDF/DOCX.')
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(headless=False)
        try:
            page = browser.new_page()
            page.goto(url, wait_until='domcontentloaded', timeout=60000)
            print('Open the application form in this browser (follow Apply if needed).')
            input('Once the form is visible, press Enter here to fill it: ')
            page = browser.contexts[0].pages[-1]
            filled = []
            for frame in page.frames:
                filled.extend(fill_form(frame, contact_values(), resume))
            print('Filled:', ', '.join(filled) or 'No supported fields found.')
            print('Review all fields in the browser. Complete unanswered questions yourself.')
            print('Cover letter is optional. Nothing has been submitted or marked applied.')
            input('Press Enter here only when finished, to close the browser: ')
        finally:
            browser.close()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    target = parser.add_mutually_exclusive_group(required=True)
    target.add_argument('--job-id')
    target.add_argument('--url')
    parser.add_argument('--resume', default=config.APPLICATION_RESUME_PATH)
    args = parser.parse_args()
    url = args.url
    if args.job_id:
        from .db import Job, Session
        with Session() as session:
            job = session.get(Job, args.job_id)
            if job is None:
                parser.error('Job not found.')
            if job.status == 'applied':
                parser.error('This job is already marked applied.')
            url = job.url
    run(url, args.resume)


if __name__ == '__main__':
    main()

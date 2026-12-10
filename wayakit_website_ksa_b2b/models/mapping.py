"""Pure logic of the B2B KSA website forms and header (no Odoo imports).

Kept Odoo-free so it can be checked standalone (tests put models/ on sys.path and
`import mapping`). models/mail_mail.py, models/website.py and controllers/form.py import it.
"""
import re

# Hidden "subject" inputs of the forms (views/page_home.xml, views/page_contact.xml) and the
# request type each one means. The e-mail goes out From the company address: anything else
# posted on B2B KSA gets DEFAULT_SUBJECT, never text chosen by an anonymous visitor.
SUBJECT_KINDS = {
    'B2B KSA web — DEMO': 'DEMO',
    'B2B KSA web — Quotation': 'Quotation',
    'B2B KSA web — Question': 'Question',
}
ALLOWED_SUBJECTS = frozenset(SUBJECT_KINDS)
DEFAULT_SUBJECT = 'B2B KSA web — Form'
DEFAULT_KIND = 'Form'

# Inputs every form posts that are plumbing, not something the visitor typed.
TECHNICAL_FIELDS = frozenset({
    'email_to', 'subject', 'website_form_signature', 'csrf_token', 'context',
    'recaptcha_token_response', 'turnstile_captcha',
    # Whitelisted mail.mail fields no KSA form posts (dropped by models/mail_mail.py).
    'attachment_ids', 'record_name', 'body_html',
})
# Canonical input names whose label in the lead is not the name itself.
LABELS = {'email_from': 'Email'}
# Odoo's form widget pre-fills every empty tel input with "+<geoip country code>"
# (website/static/src/snippets/s_website_form/000.js): a prefix alone is no phone.
PHONE_FIELDS = frozenset({'Phone'})
_PHONE_PREFIX_ONLY = re.compile(r'^\+\d{0,4}$')

# One field never fills a lead with megabytes; the lead title stays readable in kanban.
MAX_VALUE_LEN = 4000
MAX_NAME_LEN = 120

# Chatter notification of a new lead to the users of the lead_notify_users parameter.
NOTIFY_TITLE = 'New lead from the B2B KSA website'
# Separators accepted in a list parameter: commas as documented, plus ; and newlines that a
# hand-typed value may contain. Never whitespace: it is not a separator in a login.
_LIST_SEPARATORS = re.compile(r'[,;\n\r]+')

# First path segment -> header section highlighted in the menu. Industry and sector pages
# all live under /industries/.
SECTIONS = {
    'home': 'home',
    'industries': 'industries',
    'products': 'products',
    'science': 'science',
    'certifications': 'certifications',
    'about': 'about',
    'contact': 'contact',
    'press': 'press',
}
# Odoo prefixes non-default languages (/ar/..., /ar_SA/...). No section is 2 letters long.
_LANG_SEGMENT = re.compile(r'^[a-z]{2}(?:_[a-z0-9]{2,4})?$', re.IGNORECASE)


def clean_subject(subject):
    """The subject the e-mail may carry: one of ours, else DEFAULT_SUBJECT."""
    return subject if subject in ALLOWED_SUBJECTS else DEFAULT_SUBJECT


def lead_kind(subject):
    """'DEMO' | 'Quotation' | 'Question' for our subjects, DEFAULT_KIND for anything else."""
    return SUBJECT_KINDS.get(subject, DEFAULT_KIND)


def clean_text(value, limit=MAX_VALUE_LEN):
    """Stripped text cut to `limit` characters; '' for empty or non-text values (files)."""
    if not isinstance(value, str):
        return ''
    return value.strip()[:limit]


def clean_phone(value, limit=64):
    """clean_text of a phone, '' when it is only "+" and up to 4 digits (the pre-filled prefix)."""
    text = clean_text(value, limit)
    return '' if _PHONE_PREFIX_ONLY.match(text) else text


def form_fields(form):
    """[(label, value)] of what the visitor filled in, in the order the form posted it.

    Technical inputs, empty values, a phone that is only the pre-filled country prefix and
    anything that is not text (uploaded files) are left out.
    """
    fields = []
    for name, value in (form or {}).items():
        if not isinstance(name, str) or name in TECHNICAL_FIELDS:
            continue
        text = clean_phone(value, MAX_VALUE_LEN) if name in PHONE_FIELDS else clean_text(value)
        if text:
            fields.append((LABELS.get(name, name), text))
    return fields


def lead_description(form):
    """Plain-text lead notes: the request type, then one "Label: value" line per field.

    Plain text on purpose: the caller escapes it into HTML, so nothing typed by a visitor
    ever reaches the lead as markup.
    """
    kind = lead_kind(clean_subject((form or {}).get('subject')))
    lines = ['Request: %s' % kind]
    lines += ['%s: %s' % field for field in form_fields(form)]
    return '\n'.join(lines)


def lead_values(form):
    """crm.lead values that come from the submission itself (no Odoo ids).

    name = "<DEMO|Quotation|Question|Form> — <Company, else Name, else e-mail>".
    """
    form = form or {}
    kind = lead_kind(clean_subject(form.get('subject')))
    company = clean_text(form.get('Company'), MAX_NAME_LEN)
    contact = clean_text(form.get('Name'), MAX_NAME_LEN)
    email = clean_text(form.get('email_from'), 254)
    who = company or contact or email or 'B2B KSA web'
    return {
        'name': '%s — %s' % (kind, who),
        'contact_name': contact or False,
        'partner_name': company or False,
        'email_from': email or False,
        'phone': clean_phone(form.get('Phone')) or False,
        'description': lead_description(form),
    }


def parse_logins(value):
    """Logins of a comma separated system parameter: stripped, lower-cased, de-duplicated.

    First occurrence order is kept; empty entries are dropped; [] for an empty or non-text value.
    """
    if not isinstance(value, str):
        return []
    logins = []
    for entry in _LIST_SEPARATORS.split(value):
        login = entry.strip().lower()
        if login and login not in logins:
            logins.append(login)
    return logins


def lead_notification(form):
    """(title, [(label, text)]) of the chatter message announcing the lead of a submission.

    title = "New lead from the B2B KSA website: <lead name>"; lines = Mode, then Company,
    Contact, Email and Phone when filled in. Plain text: the caller escapes it into HTML.
    """
    form = form or {}
    values = lead_values(form)
    lines = [('Mode', lead_kind(clean_subject(form.get('subject'))))]
    for label, key in (('Company', 'partner_name'), ('Contact', 'contact_name'),
                       ('Email', 'email_from'), ('Phone', 'phone')):
        if values[key]:
            lines.append((label, values[key]))
    return '%s: %s' % (NOTIFY_TITLE, values['name']), lines


def parse_id(value):
    """Positive int from a system parameter value, None when empty or not a number."""
    try:
        number = int(str(value).strip())
    except (TypeError, ValueError):
        return None
    return number if number > 0 else None


def active_section(path):
    """Header section of a URL path: 'home', 'industries', 'products', ... or '' (none)."""
    parts = [part for part in (path or '').split('/') if part]
    if parts and _LANG_SEGMENT.match(parts[0]):
        parts = parts[1:]
    if not parts:
        return 'home'
    return SECTIONS.get(parts[0].lower(), '')

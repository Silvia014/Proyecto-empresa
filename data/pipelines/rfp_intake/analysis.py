"""Convert, classify and analyse Brasaland RFPs using source-backed rules."""

from pathlib import Path
import re
import unicodedata

from pypdf import PdfReader

DEPARTMENTS = {
    "marketing": ("Camila Ospina", r"brand|marca|exclusiv|deadline|fecha limite|propos|cotiza|client|partner"),
    "operaciones": ("Felipe Guerrero", r"catering|concession|concesion|event|evento|serve|servicio|staff|resort|employee|diner|persona|empleado|setup|montaje"),
    "procurement": ("Lucía Fernández", r"menu|ingredient|insumo|supplier|proveedor|budget|presupuesto|employee|diner|persona|empleado|volume|volumen|resort|usd|cop"),
    "training": ("Jake Morrison", r"new recipe|new .{0,30}menu|signature menu|custom menu|nuev[oa].{0,30}(?:receta|menu)|certif|training|capacit|quality standard"),
}
UNKNOWN_DEPARTMENT = re.compile(r"\b(?:department|departamento|equipo)\s+(?:of\s+|de\s+)?([A-Za-zÁÉÍÓÚÑáéíóúñ][\w -]{1,43})", re.I)


def fold(text):
    return "".join(c for c in unicodedata.normalize("NFKD", text.casefold()) if not unicodedata.combining(c))


def pdf_to_markdown(path: Path) -> str:
    """pypdf equivalent conversion: ordered page headings and Markdown paragraphs."""
    reader = PdfReader(path)
    if reader.is_encrypted or not 1 <= len(reader.pages) <= 100:
        raise ValueError("The PDF is encrypted, empty, or exceeds 100 pages.")
    pages = []
    size = 0
    for index, page in enumerate(reader.pages, 1):
        content = (page.extract_text() or "").replace("\x00", "").replace("\x7f", "-").strip()
        size += len(content)
        if size > 200_000:
            raise ValueError("The PDF contains too much text to analyse.")
        if content:
            pages.append(f"## Page {index}\n\n{content}")
    if not pages:
        raise ValueError("The PDF has no extractable text. Upload a text PDF or an OCR version.")
    return "\n\n".join(pages)


def extracts(markdown):
    rows = []
    page = 1
    for line in markdown.splitlines():
        heading = re.fullmatch(r"## Page (\d+)", line)
        if heading:
            page = int(heading[1])
        elif line.strip():
            rows.append({"page": page, "quote": line.strip()})
    return rows


def classify(markdown):
    text = fold(markdown)
    service = next((name for name, pattern in (
        ("co_branding", r"co[- ]?brand|marca compartida|marca conjunta"),
        ("concession", r"concession|concesion"),
        ("recurring_catering", r"catering|alimentacion institucional"),
    ) if re.search(pattern, text)), None)
    commercial = bool(re.search(r"request for proposal|\brfp\b|propos(?:al|icion)|propuest|cotiza|quote|pricing|presupuesto|offer|oferta", text))
    concrete = bool(re.search(
        r"\b\d[\d,.]*\s+(?:staff|employees?|diners?|persons?|people|covers?|guests?|locations?|resorts?|sites?|months?|years?|"
        r"empleados?|personas?|comensales?|sedes?|meses?|anos?|eventos?|events?)\b|"
        r"\b(?:every (?:monday|tuesday|wednesday|thursday|friday|week)|cada (?:lunes|martes|miercoles|jueves|viernes|semana))\b",
        text,
    ))
    if not (service and commercial and concrete):
        return {"valid": False, "reason": "No supported commercial proposal request with a concrete Brasaland service scope was found."}
    return {"valid": True, "service_type": service, "reason": "Commercial request with a concrete service scope."}


def readability(markdown):
    text = re.sub(r"^## Page \d+$", "", markdown, flags=re.M)
    words = re.findall(r"[^\W\d_]+", text, re.UNICODE)
    if not words:
        return {"words": 0, "sentences": 0, "estimated_tokens": 0, "flesch_kincaid_approx": None, "gunning_fog_approx": None}
    sentences = max(1, len(re.findall(r"[.!?]+(?=\s|$)", text)))
    syllables = [max(1, len(re.findall(r"[aeiouy]+", fold(word)))) for word in words]
    per_sentence = len(words) / sentences
    return {
        "words": len(words), "sentences": sentences, "estimated_tokens": (len(text) + 3) // 4,
        "flesch_kincaid_approx": round(0.39 * per_sentence + 11.8 * sum(syllables) / len(words) - 15.59, 2),
        "gunning_fog_approx": round(0.4 * (per_sentence + 100 * sum(n >= 3 for n in syllables) / len(words)), 2),
    }


def _find(rows, pattern):
    return next((row for row in rows if re.search(pattern, fold(row["quote"]))), None)


def metadata_for(rows, service_type, metrics):
    def value(pattern):
        row = _find(rows, pattern)
        return row["quote"][:500] if row else None

    text = "\n".join(row["quote"] for row in rows)
    # Values are copied from source lines. Dates and currencies are not inferred.
    client = value(r"^(?:issuing organization|client(?:e)?|company|organizacion(?: emisora)?|from|de):\s|^(?:somos|we are)\s+.+?[,—]|^[^:—]+[—–]\s*(?:bogota|medellin|miami|orlando|cali)")
    location = value(r"\b(?:new office|nueva oficina|service location|lugar del servicio)\b") or value(r"\b(?:office|oficina|service|servicio|venue|resorts?|sede|event|evento)\b.{0,75}\b(?:florida|medellin|bogota|orlando|miami|cali|colombia)\b")
    fields = {
        "client_name": client,
        "location": location or value(r"^(?:location|ubicacion):"),
        "service_type": service_type,
        "scope": value(r"\b\d[\d,.]*\s+(?:employees?|staff|diners?|people|resorts?|locations?|meses?|months?|empleados?|personas?|sedes?|comensales?)\b"),
        "deadline": value(r"deadline|fecha limite|proposal(?:s)? due|reply (?:by|before)|respond (?:by|before)|response due|antes del|send .{0,40} by\b"),
        "budget_range": value(r"budget|presupuesto|\busd\b|\bcop\b|\$\s*\d"),
    }
    sources = {}
    for key, candidate in fields.items():
        if isinstance(candidate, str) and candidate in text and key != "service_type":
            sources[key] = next(row["page"] for row in rows if candidate in row["quote"])
    if location:
        city = re.search(r"\b(?:Florida|Medell[ií]n|Bogot[aá]|Orlando|Miami|Cali|Colombia)\b", location, re.I)
        if city:
            fields["location"] = city[0]
    if client:
        fields["client_name"] = re.split(r"\s*[—–]|,(?=\s+(?:una empresa|a company))", re.sub(
            r"^(?:[^:]+:\s*|somos\s+|we are\s+)", "", client, flags=re.I,
        ), maxsplit=1)[0].strip()
    scope_context = [row for row in rows if re.search(
        r"\b(?:scope of work|alcance|contrato por|contract (?:for|term)|standard menu|menu estandar)\b",
        fold(row["quote"]),
    )][:8]
    return {**fields, "scope_context": scope_context, "source_pages": sources, "readability": metrics}


def orchestrate(rows, metadata):
    text = fold("\n".join(row["quote"] for row in rows))
    departments = ["marketing", "operaciones", "procurement"]
    if re.search(DEPARTMENTS["training"][1], text):
        departments.append("training")
    known = r"marketing|operations|operaciones|procurement|purchasing|compras|training|capacitacion|quality|calidad"
    unknown = []
    for row in rows:
        for match in UNKNOWN_DEPARTMENT.finditer(row["quote"]):
            name = match[1].strip()
            if not re.match(known, fold(name)):
                unknown.append({"mentioned_department": name, "page": row["page"], "quote": row["quote"][:450]})
    tasks = {
        department: [row for row in rows if re.search(DEPARTMENTS[department][1], fold(row["quote"]))][:24]
        for department in departments
    }
    return {**metadata, "departments_needed": departments}, tasks, unknown


QUESTIONS = {
    "marketing": {"client_name": "Who is the client contact?", "deadline": "When is the proposal due?"},
    "operaciones": {"scope": "Confirm covers, cadence, locations and contract length.", "location": "Where will the service run?"},
    "procurement": {"scope": "Confirm the volume and cadence needed for ingredient estimates.", "budget_range": "Is there a budget or target spend?"},
    "training": {},
}
REVIEW = {
    "marketing": "Confirm brand terms, exclusivity and offer validity.",
    "operaciones": "Verify capacity, staffing, setup lead time and cost per event.",
    "procurement": "Confirm ingredient estimates and supplier lead times against the stated volume.",
    "training": "Confirm recipe development, quality standards and certification lead time.",
}
FIGURES = re.compile(
    r"(?P<value>\d[\d,.]*)\s+(?P<unit>employee[s]?|diner[s]?|people|guest[s]?|cover[s]?|empleado[s]?|persona[s]?|comensal(?:es)?)\b",
    re.I,
)


def analyse_department(department, metadata, relevant_extracts):
    owner, _ = DEPARTMENTS[department]
    citations = [{"page": row["page"], "quote": row["quote"][:500]} for row in relevant_extracts]
    figures = []
    for source in citations:
        for match in FIGURES.finditer(source["quote"]):
            period = re.search(r"\b(?:per|every|each|por|cada)\s+(?:event|week|month|evento|semana|mes)\b", fold(source["quote"]))
            figures.append({"field": "headcount", "value": match["value"], "cadence": period[0] if period else None, **source})
    questions = [question for field, question in QUESTIONS[department].items() if not metadata.get(field)]
    if not citations:
        questions.append("Which source section defines this department’s requirements?")
    return {
        "department_id": department, "owner": owner,
        "key_aspects": {"evidence": citations, "figures": figures, "open_questions": questions, "review_action": REVIEW[department]},
    }


def synthesize(ticket_id, metadata, sections, unresolved):
    claims = {}
    for section in sections:
        for claim in section["key_aspects"]["figures"]:
            claims.setdefault(claim["field"], []).append({"department_id": section["department_id"], **claim})
    conflicts = []
    for field, candidates in claims.items():
        if len({(row["value"], row["cadence"]) for row in candidates}) > 1:
            conflicts.append({"field": field, "claims": candidates, "owner": "Camila Ospina",
                              "open_question": "Confirm the intended headcount and cadence before costing."})
    missing_metadata = [name for name in ("client_name", "location", "scope", "deadline", "budget_range")
                        if not metadata.get(name)]
    return {
        "ticket_id": ticket_id, "marketing_owner": "Camila Ospina", "workstreams": sections,
        "unresolved_routing": unresolved, "conflicts": conflicts, "missing_metadata": missing_metadata,
        "open_questions": [{"department_id": row["department_id"], "owner": row["owner"], "question": question}
                           for row in sections for question in row["key_aspects"]["open_questions"]],
    }

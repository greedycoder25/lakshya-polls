"""
generate_motivation.py
======================
Generates a daily JEE motivation image:
  1. Groq writes a high-quality quote (English / Hinglish, no attribution, no branding)
  2. Fetches a random IIT Roorkee campus photo from Wikimedia Commons (free-licensed images)
     and uses it as the card background. If that fails, a gradient background is used.
  3. Pillow renders the quote on top with the Montserrat font (photo credit in the footer)
  4. Saves to motivation_images/ folder

Needs in the repo root (next to this file):
  Montserrat-Bold.ttf        (required)
  Montserrat-Regular.ttf     (optional)
  Montserrat-Italic.ttf      (optional)

Usage:
  python generate_motivation.py              # today's image
  python generate_motivation.py --preview 6  # 6 samples
  python generate_motivation.py --category comeback_after_failure
  python generate_motivation.py --no-photo   # plain gradient background
"""

import os, sys, json, random, argparse, re, io, html
from datetime import date
from pathlib import Path
import requests
from groq import Groq
from PIL import Image, ImageDraw, ImageFont

# ─── CONFIG ────────────────────────────────────────────────────────────────────

GROQ_API_KEY = os.environ.get("GROQ_API_KEY", "")
GROQ_MODEL   = "openai/gpt-oss-120b"      # llama-3.3-70b-versatile is retired
FONT_DIR     = Path(__file__).parent

FONT_BOLD    = str(FONT_DIR / "Montserrat-Bold.ttf")
FONT_REG     = str(FONT_DIR / "Montserrat-Regular.ttf")
FONT_ITALIC  = str(FONT_DIR / "Montserrat-Italic.ttf")

OUTPUT_DIR = Path(__file__).parent / "motivation_images"
OUTPUT_DIR.mkdir(exist_ok=True)

IMG_W, IMG_H = 1080, 1080

# Filled in by generate_today() so the caller can log / email the quote text
LAST_QUOTE        = ""
LAST_PHOTO_CREDIT = ""     # non-empty when a campus photo was used
LAST_FETCH_ERROR  = ""     # why the last campus-photo fetch failed (for logs / alert emails)
_fetch_errors     = []

# ─── IIT ROORKEE CAMPUS PHOTO (Wikimedia Commons) ─────────────────────────────
# Images come from Wikimedia Commons (free licences: CC BY / CC BY-SA / public domain).
# The photographer + licence are printed in the card footer as attribution.

USE_CAMPUS_PHOTO = True                       # False = always use the gradient background
CAMPUS_CATEGORY  = "Category:IIT Roorkee"
COMMONS_API      = "https://commons.wikimedia.org/w/api.php"
COMMONS_HEADERS  = {
    "User-Agent": "LakshyaJEEBot/1.0 (JEE mentorship automation; github.com/greedycoder25/lakshya-polls)"
}
SENT_CAMPUS_FILE = Path("sent_campus_photos.json")   # remembers photos already posted

_BAD_TITLE  = re.compile(r"logo|map|flag|emblem|seal|diagram|signature|certificate|poster|stamp|egret|bird", re.I)
_BAD_SUBCAT = re.compile(r"alumni|people|faculty|student|persons|portrait|logo", re.I)

# ─── PALETTES ─────────────────────────────────────────────────────────────────
# (top_color, bottom_color, accent_color, text_color)

PALETTES = [
    # Deep navy blue
    ((8, 15, 50),    (15, 50, 130),   (80, 160, 255),  (255, 255, 255)),
    # Midnight purple
    ((25, 5,  55),   (60, 15, 120),   (180, 100, 255), (255, 255, 255)),
    # Dark teal
    ((5,  40, 50),   (10, 90, 110),   (0,  210, 200),  (255, 255, 255)),
    # Charcoal with orange
    ((20, 20, 22),   (45, 42, 38),    (255, 140, 0),   (255, 255, 255)),
    # Deep green
    ((5,  35, 25),   (10, 80,  55),   (60, 220, 130),  (255, 255, 255)),
    # Slate black with cyan
    ((12, 15, 22),   (30, 35, 50),    (0,  200, 255),  (255, 255, 255)),
    # Dark maroon
    ((45, 5,  5),    (100, 18, 18),   (255, 100, 80),  (255, 255, 255)),
    # Navy + gold
    ((8,  12, 45),   (18, 28, 75),    (255, 195, 40),  (255, 255, 255)),
    # Dark indigo
    ((20, 20, 70),   (40, 40, 120),   (150, 180, 255), (255, 255, 255)),
    # Forest dark
    ((10, 28, 20),   (20, 65, 45),    (100, 255, 160), (255, 255, 255)),
    # Warm charcoal
    ((30, 22, 15),   (60, 45, 30),    (255, 180, 80),  (255, 255, 255)),
    # Cold steel
    ((18, 22, 30),   (38, 48, 65),    (140, 200, 255), (255, 255, 255)),
    # Dark violet
    ((30, 10, 60),   (70, 25, 130),   (220, 150, 255), (255, 255, 255)),
    # Near black + lime
    ((12, 18, 12),   (25, 45, 25),    (120, 255, 100), (255, 255, 255)),
    # Obsidian + rose
    ((20, 15, 20),   (45, 30, 45),    (255, 130, 180), (255, 255, 255)),
]

# ─── QUOTE CATEGORIES ─────────────────────────────────────────────────────────

CATEGORIES = [
    "discipline_and_consistency",
    "exam_pressure_and_fear",
    "parents_sacrifice",
    "comeback_after_failure",
    "late_night_study_grind",
    "mock_test_mindset",
    "iit_dream_and_visualization",
    "competition_mindset",
    "time_as_currency",
    "subject_mastery_physics",
    "subject_mastery_maths",
    "mental_toughness",
]

# ─── GROQ SYSTEM PROMPT ───────────────────────────────────────────────────────

SYSTEM_PROMPT = """You write deeply authentic motivational quotes for JEE/IIT aspirants in ENGLISH OR HINGLISH.

Your quotes must feel RAW and REAL — like something a JEE topper, a beloved mentor, or a desperate-but-hungry student actually thinks at 2 AM, NOT a LinkedIn post.

STRICT RULES:
✅ ENGLISH OR HINGLISH — no Hindi, no transliteration, no Devanagari
✅ Specific to JEE reality: mock ranks, rank drops, 3 AM studying, Kota pressure, PCM formulas, parents' sacrifices
✅ Short to medium length: 1–4 lines max. Punchy. No essays.
✅ Emotion first — the student must FEEL seen, not lectured
✅ Vary the style: some fierce, some poetic, some raw and honest, some darkly funny

BANNED PHRASES (NEVER use these):
❌ "Never give up" / "Keep going" / "Believe in yourself"
❌ "Success comes to those who work hard"
❌ "You can do it" / "Stay focused" / "Dream big"
❌ Any generic motivational cliché

GREAT EXAMPLES (study these closely):
- "Your rank dropped 3000. Your parents said nothing. That silence is the heaviest weight you'll ever carry into an exam room."
- "The integration you couldn't solve at midnight — that's the one on JEE paper. Sit back down."
- "You didn't come this far to scroll reels at 11 PM. You came this far to make 11 PM count."
- "Every topper in that rank list had a night they wanted to quit. You're in that night right now. Stay."
- "Kota didn't break you. The idea of going home empty-handed will."
- "Not sleeping isn't dedication. Understanding the derivation is. Know the difference."
- "The student who scores 99 percentile doesn't work harder than you. They waste less."
- "Your mock test is a mirror. You don't break the mirror because you don't like what you see."

RETURN: Only a raw JSON object. No markdown. No explanation.
{
  "quote": "the quote text, use \\n for line breaks",
  "style": "fierce" | "raw" | "poetic" | "darkly_honest" | "sharp"
}"""

DEMO_QUOTES = [
    {"quote": "Your rank dropped 3000.\nYour parents said nothing.\nThat silence is the heaviest weight\nyou'll carry into an exam room.", "style": "raw"},
    {"quote": "The integration you couldn't solve at midnight —\nthat's the one on JEE paper.\nSit back down.", "style": "fierce"},
    {"quote": "Every topper in that rank list\nhad a night they wanted to quit.\nYou're in that night right now.\nStay.", "style": "poetic"},
    {"quote": "The student who scores 99 percentile\ndoesn't work harder than you.\nThey waste less.", "style": "sharp"},
    {"quote": "Not sleeping isn't dedication.\nUnderstanding the derivation is.\nKnow the difference.", "style": "sharp"},
    {"quote": "Your mock test is a mirror.\nYou don't break the mirror\nbecause you don't like what you see.", "style": "darkly_honest"},
]


def get_quote(category: str = None, day_seed: int = None) -> dict:
    """Returns {"quote": "...", "style": "..."}. Never raises — falls back to a demo quote."""
    if not GROQ_API_KEY:
        return random.choice(DEMO_QUOTES)

    client = Groq(api_key=GROQ_API_KEY)
    cat = category or random.choice(CATEGORIES)

    user_msg = f"""Write ONE quote for category: {cat}
Date: {date.today().isoformat()}
Variety seed: {random.randint(1, 10**6)}

Remember: ENGLISH OR HINGLISH. Specific to JEE. No clichés. Make it hit."""

    try:
        resp = client.chat.completions.create(
            model=GROQ_MODEL,
            messages=[
                {"role": "system", "content": SYSTEM_PROMPT},
                {"role": "user",   "content": user_msg},
            ],
            temperature=1.0,
            max_tokens=800,        # gpt-oss is a reasoning model: leave room for thinking tokens
            response_format={"type": "json_object"},
        )
        raw = (resp.choices[0].message.content or "").strip()
        if not raw:
            print("[WARN] Groq returned an empty response — using a demo quote")
            return random.choice(DEMO_QUOTES)
        try:
            data = json.loads(raw)
        except Exception:
            data = {"quote": raw, "style": "fierce"}
        if str(data.get("quote", "")).strip():
            return data
        print("[WARN] Groq returned an empty quote — using a demo quote")
    except Exception as e:
        print(f"[WARN] Groq quote failed: {e}")

    return random.choice(DEMO_QUOTES)


# ─── GRADIENT HELPERS ─────────────────────────────────────────────────────────

def lerp(a, b, t):
    return tuple(int(a[i] + (b[i] - a[i]) * t) for i in range(3))


def make_gradient(w, h, top, bottom):
    img = Image.new("RGB", (w, h))
    px  = img.load()
    for y in range(h):
        for x in range(w):
            # Diagonal gradient — more dynamic than flat vertical
            t = (x / w) * 0.35 + (y / h) * 0.65
            px[x, y] = lerp(top, bottom, t)
    return img


def add_noise(img, intensity=7):
    import random as rnd
    draw = ImageDraw.Draw(img)
    w, h = img.size
    for _ in range(w * h // 50):
        x = rnd.randint(0, w - 1)
        y = rnd.randint(0, h - 1)
        v = rnd.randint(-intensity, intensity)
        px = img.getpixel((x, y))
        draw.point((x, y), fill=tuple(max(0, min(255, px[i] + v)) for i in range(3)))
    return img


def draw_accents(draw, w, h, accent, style):
    if style == "circles":
        draw.ellipse([(w - 280, -130), (w + 80,  220)], outline=(*accent, 40), width=2)
        draw.ellipse([(w - 180, -30),  (w - 10,  140)], outline=(*accent, 25), width=1)
        draw.ellipse([(-100, h - 220), (160, h + 100)], outline=(*accent, 35), width=2)

    elif style == "lines":
        for i in range(0, 220, 32):
            draw.line([(w - 240 + i, 0), (w, 240 - i)], fill=(*accent, 35), width=1)
        for i in range(0, 160, 28):
            draw.line([(0, h - 160 + i), (160 - i, h)], fill=(*accent, 28), width=1)

    elif style == "dots":
        for gx in range(w - 200, w - 30, 24):
            for gy in range(h - 200, h - 30, 24):
                draw.ellipse([(gx, gy), (gx + 5, gy + 5)], fill=(*accent, 65))
        for gx in range(30, 200, 24):
            for gy in range(30, 200, 24):
                draw.ellipse([(gx, gy), (gx + 5, gy + 5)], fill=(*accent, 50))

    elif style == "brackets":
        bw = 55
        lw = 3
        # top-left bracket
        draw.line([(85, 85), (85, 230)],       fill=(*accent, 90), width=lw)
        draw.line([(85, 85), (85 + bw, 85)],   fill=(*accent, 90), width=lw)
        draw.line([(85, 230), (85 + bw, 230)], fill=(*accent, 90), width=lw)
        # bottom-right bracket
        draw.line([(w-85, h-85),  (w-85, h-230)],        fill=(*accent, 90), width=lw)
        draw.line([(w-85, h-85),  (w-85-bw, h-85)],      fill=(*accent, 90), width=lw)
        draw.line([(w-85, h-230), (w-85-bw, h-230)],     fill=(*accent, 90), width=lw)

    elif style == "corner_fills":
        # Subtle filled triangles at corners
        draw.polygon([(0, 0), (0, 120), (120, 0)],        fill=(*accent, 18))
        draw.polygon([(w, h), (w, h-120), (w-120, h)],    fill=(*accent, 18))

    # Always: thin top accent bar
    draw.rectangle([(0, 0), (w, 6)], fill=(*accent, 220))


def load_font(path, size):
    try:
        return ImageFont.truetype(path, size)
    except Exception:
        return ImageFont.load_default()


def wrap_text(text, font, draw, max_w):
    """Wrap text to fit max_w pixels."""
    result = []
    for para in text.split('\n'):
        words = para.split()
        if not words:
            result.append("")
            continue
        line = ""
        for word in words:
            test = (line + " " + word).strip()
            if draw.textbbox((0, 0), test, font=font)[2] <= max_w:
                line = test
            else:
                if line:
                    result.append(line)
                line = word
        if line:
            result.append(line)
    return result


# ─── CAMPUS PHOTO FETCHING ────────────────────────────────────────────────────

_IMG_PROPS = {"prop": "imageinfo", "iiprop": "url|size|mime|extmetadata", "iiurlwidth": 1400}


def _commons_get(params: dict) -> dict:
    base = {"format": "json", "formatversion": "2"}
    r = requests.get(COMMONS_API, params={**base, **params}, headers=COMMONS_HEADERS, timeout=20)
    r.raise_for_status()
    return r.json()


def _files_from_pages(data: dict) -> list:
    out = []
    for page in data.get("query", {}).get("pages", []):
        infos = page.get("imageinfo") or []
        if infos:
            out.append({"title": page.get("title", ""), "info": infos[0]})
    return out


def _query_all(params: dict, max_pages: int = 3) -> list:
    """Run a Commons query, following 'continue' tokens (imageinfo is capped at 50 per request)."""
    out, cont = [], {}
    for _ in range(max_pages):
        data = _commons_get({**params, **cont})
        out += _files_from_pages(data)
        cont = data.get("continue")
        if not cont:
            break
    return out


def _category_files(category: str) -> list:
    return _query_all({
        "action": "query", "generator": "categorymembers",
        "gcmtitle": category, "gcmtype": "file", "gcmlimit": 50, **_IMG_PROPS,
    })


def _subcategories(category: str) -> list:
    data = _commons_get({
        "action": "query", "list": "categorymembers",
        "cmtitle": category, "cmtype": "subcat", "cmlimit": 50,
    })
    return [m.get("title", "") for m in data.get("query", {}).get("categorymembers", [])]


def _search_files(term: str) -> list:
    return _query_all({
        "action": "query", "generator": "search",
        "gsrsearch": term, "gsrnamespace": 6, "gsrlimit": 50, **_IMG_PROPS,
    })


def _is_usable(item: dict) -> bool:
    info = item["info"]
    if info.get("mime") not in ("image/jpeg", "image/png"):
        return False
    if (info.get("width") or 0) < 900 or (info.get("height") or 0) < 600:
        return False
    if _BAD_TITLE.search(item["title"]):
        return False
    return True


def _campus_pool() -> list:
    items = []
    try:
        items += _category_files(CAMPUS_CATEGORY)
    except Exception as e:
        _fetch_errors.append(f"category: {e}")
        print(f"[WARN] Commons category fetch failed: {e}")
    try:
        subs = [s for s in _subcategories(CAMPUS_CATEGORY) if not _BAD_SUBCAT.search(s)]
        for sub in subs[:6]:
            items += _category_files(sub)
    except Exception as e:
        _fetch_errors.append(f"subcategory: {e}")
        print(f"[WARN] Commons subcategory fetch failed: {e}")
    if len(items) < 8:
        try:
            items += _search_files("IIT Roorkee campus")
        except Exception as e:
            _fetch_errors.append(f"search: {e}")
            print(f"[WARN] Commons search failed: {e}")

    unique = {}
    for it in items:
        if it["title"] and it["title"] not in unique and _is_usable(it):
            unique[it["title"]] = it
    return sorted(unique.values(), key=lambda x: x["title"])


def _clean_meta(value, maxlen=60) -> str:
    value = re.sub(r"<[^>]+>", "", value or "")
    value = html.unescape(value)
    value = re.sub(r"\s+", " ", value).strip()
    return value[:maxlen]


def _load_sent_campus(sent_file: Path = SENT_CAMPUS_FILE) -> list:
    try:
        return list(json.loads(Path(sent_file).read_text()).get("sent", []))
    except Exception:
        return []


def _save_sent_campus(sent: list, sent_file: Path = SENT_CAMPUS_FILE):
    try:
        Path(sent_file).write_text(json.dumps({"sent": sent[-200:]}, ensure_ascii=False, indent=2))
    except Exception as e:
        print(f"[WARN] Could not save {sent_file}: {e}")


def mark_campus_photo_sent(title: str, sent_file: Path = SENT_CAMPUS_FILE):
    sent = _load_sent_campus(sent_file)
    if title not in sent:
        sent.append(title)
    _save_sent_campus(sent, sent_file)


def fetch_campus_photo(sent_file: Path = SENT_CAMPUS_FILE):
    """
    Picks a random, not-yet-used IIT Roorkee photo from Wikimedia Commons.
    Returns {"image": PIL.Image, "credit": str, "title": str} or None on any failure.
    """
    global LAST_FETCH_ERROR
    LAST_FETCH_ERROR = ""
    _fetch_errors.clear()
    try:
        pool = _campus_pool()
        print(f"      Found {len(pool)} usable campus photos on Commons")
        if not pool:
            LAST_FETCH_ERROR = "; ".join(_fetch_errors) or "Wikimedia Commons returned no usable photos"
            return None

        sent  = set(_load_sent_campus(sent_file))
        fresh = [p for p in pool if p["title"] not in sent]
        if not fresh:                       # everything used once — start a new cycle
            _save_sent_campus([], sent_file)
            fresh = pool
        item = random.choice(fresh)
        info = item["info"]

        url = info.get("thumburl") or info.get("url")
        r = requests.get(url, headers=COMMONS_HEADERS, timeout=40)
        r.raise_for_status()
        img = Image.open(io.BytesIO(r.content)).convert("RGB")

        meta    = info.get("extmetadata") or {}
        artist  = _clean_meta((meta.get("Artist") or {}).get("value"), 40)
        licence = _clean_meta((meta.get("LicenseShortName") or {}).get("value"), 24)
        parts   = [f"Photo: {artist}" if artist else "Photo", licence, "Wikimedia Commons"]
        credit  = " · ".join(p for p in parts if p)
        return {"image": img, "credit": credit, "title": item["title"]}
    except Exception as e:
        LAST_FETCH_ERROR = f"{type(e).__name__}: {e}"
        print(f"[WARN] Campus photo fetch failed: {e}")
        return None


def cover_crop(img: Image.Image, w: int, h: int) -> Image.Image:
    """Scale + center-crop so the photo fills w x h with no empty borders."""
    iw, ih = img.size
    scale  = max(w / iw, h / ih)
    nw, nh = int(iw * scale) + 1, int(ih * scale) + 1
    img    = img.resize((nw, nh), Image.LANCZOS)
    left, top = (nw - w) // 2, (nh - h) // 2
    return img.crop((left, top, left + w, top + h))


def prepare_photo_background(photo: Image.Image, w: int, h: int) -> Image.Image:
    """Crop the photo to the card size and darken it (more in the middle) so white text stays readable."""
    base    = cover_crop(photo, w, h).convert("RGBA")
    overlay = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    od      = ImageDraw.Draw(overlay)
    for y in range(h):
        mid = 1 - abs(2 * y / h - 1)            # 0 at top/bottom edges, 1 in the middle
        od.line([(0, y), (w, y)], fill=(0, 0, 0, int(125 + 60 * mid)))
    return Image.alpha_composite(base, overlay).convert("RGB")


# ─── MAIN RENDER ──────────────────────────────────────────────────────────────

def render(quote_data: dict, palette_idx: int = None, photo: Image.Image = None, credit: str = "") -> Image.Image:
    w, h = IMG_W, IMG_H

    if palette_idx is None:
        palette_idx = random.randint(0, len(PALETTES) - 1)
    top, bottom, accent, text_col = PALETTES[palette_idx % len(PALETTES)]

    # Background: campus photo (darkened) if given, otherwise the gradient
    if photo is not None:
        img = prepare_photo_background(photo, w, h)
    else:
        img = make_gradient(w, h, top, bottom)
        img = add_noise(img, 6)

    draw = ImageDraw.Draw(img, "RGBA")
    geom = random.choice(["circles", "lines", "dots", "brackets", "corner_fills"])
    draw_accents(draw, w, h, accent, geom)

    # ── OPENING QUOTE MARK ────────────────────────────────────────────────
    qfont = load_font(FONT_BOLD, 170)
    draw.text((85, 38), "\u201C", font=qfont, fill=(*accent, 95))

    # ── QUOTE TEXT ────────────────────────────────────────────────────────
    quote = str(quote_data.get("quote", "")).replace("\\n", "\n")
    PADD  = 105
    MAX_W = w - PADD * 2

    # Auto-size font to fit
    fs, font_q, lines = 38, None, []
    for fs in [80, 72, 64, 56, 50, 44, 38]:
        font_q = load_font(FONT_BOLD, fs)
        lines  = wrap_text(quote, font_q, draw, MAX_W)
        lh     = fs + 18
        if len(lines) * lh < h * 0.60 and len(lines) <= 9:
            break

    lh      = fs + 18
    total_h = len(lines) * lh
    start_y = (h - total_h) // 2 - 30   # slightly above center

    for i, line in enumerate(lines):
        y  = start_y + i * lh
        bw = draw.textbbox((0, 0), line, font=font_q)[2]
        x  = (w - bw) // 2
        # Shadow
        draw.text((x + 3, y + 3), line, font=font_q, fill=(0, 0, 0, 85))
        # Text
        draw.text((x, y), line, font=font_q, fill=(*text_col, 255))

    # ── ACCENT DIVIDER ────────────────────────────────────────────────────
    div_y = start_y + total_h + 35
    draw.rectangle([(w//2 - 50, div_y), (w//2 + 50, div_y + 3)], fill=(*accent, 200))

    # ── FOOTER (only on photo cards): campus tag + photo credit ───────────
    if photo is not None:
        tag_font = load_font(FONT_BOLD, 26)
        tag      = "IIT ROORKEE"
        tw       = draw.textbbox((0, 0), tag, font=tag_font)[2]
        draw.text(((w - tw) // 2, h - 118), tag, font=tag_font, fill=(*accent, 235))
        if credit:
            credit_path = FONT_REG if Path(FONT_REG).exists() else FONT_BOLD
            for cs in (22, 20, 18, 16):
                cfont = load_font(credit_path, cs)
                cw    = draw.textbbox((0, 0), credit, font=cfont)[2]
                if cw <= w - 120:
                    break
            draw.text(((w - cw) // 2, h - 70), credit, font=cfont, fill=(255, 255, 255, 185))

    return img


# ─── ENTRY POINTS ─────────────────────────────────────────────────────────────

def generate_today(category=None, save=True, use_photo=None):
    """Returns the saved image Path (save=True) or the PIL image (save=False)."""
    global LAST_QUOTE, LAST_PHOTO_CREDIT

    if not Path(FONT_BOLD).exists():
        raise FileNotFoundError(
            "Montserrat-Bold.ttf is missing — upload it to the repo root next to generate_motivation.py"
        )

    today    = date.today()
    day_seed = today.toordinal()
    pal_idx  = (day_seed * 7 + 3) % len(PALETTES)

    if use_photo is None:
        use_photo = USE_CAMPUS_PHOTO

    print(f"[1/3] Generating quote (category: {category or 'auto'})...")
    q = get_quote(category=category, day_seed=day_seed)
    LAST_QUOTE = str(q.get("quote", "")).replace("\\n", "\n")
    print(f"      → {LAST_QUOTE[:70]}...")

    photo, credit, photo_title = None, "", None
    if use_photo:
        print("[2/3] Fetching an IIT Roorkee photo from Wikimedia Commons...")
        pick = fetch_campus_photo()
        if pick:
            photo, credit, photo_title = pick["image"], pick["credit"], pick["title"]
            print(f"      → {photo_title}")
        else:
            print("[WARN] No campus photo available — using the gradient background")
    LAST_PHOTO_CREDIT = credit if photo is not None else ""

    print("[3/3] Rendering...")
    img = render(q, palette_idx=pal_idx, photo=photo, credit=credit)

    if save:
        path = OUTPUT_DIR / f"motivation_{today.strftime('%Y-%m-%d')}.jpg"
        img.save(str(path), "JPEG", quality=92)
        print(f"      Saved → {path}")
        if photo_title:
            mark_campus_photo_sent(photo_title)
        return path
    return img


def generate_previews(n=6):
    print(f"Generating {n} previews...\n")
    for i in range(n):
        cat = CATEGORIES[i % len(CATEGORIES)]
        q   = get_quote(category=cat, day_seed=i * 1337)
        img = render(q, palette_idx=i)
        path = OUTPUT_DIR / f"preview_{i+1:02d}.jpg"
        img.save(str(path), "JPEG", quality=94)
        print(f"[{i+1}] {path}  — \"{str(q['quote'])[:55]}...\"")
    print("\nDone.")


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--preview",  type=int,  metavar="N")
    p.add_argument("--category", type=str,  default=None)
    p.add_argument("--no-save",  action="store_true")
    p.add_argument("--no-photo", action="store_true", help="use the gradient background only")
    args = p.parse_args()

    if args.preview:
        generate_previews(args.preview)
    else:
        generate_today(category=args.category, save=not args.no_save,
                       use_photo=False if args.no_photo else None)

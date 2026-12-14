# -*- coding: utf-8 -*-
"""
Darilni bon – Adria Resort
Streamlit aplikacija: izbira jezika + vpis podatkov -> bon za obojestranski tisk na A4.

V repozitoriju naj bodo (v isti mapi kot app.py):
    bon_spredaj.png      / bon_zadaj.png        (SLO)
    bon_spredaj-ENG.png  / bon_zadaj-ENG.png    (ENG)
    bon_spredaj-ITA.png  / bon_zadaj-ITA.png    (ITA)
    bon_spredaj-GER.png  / bon_zadaj-GER.png    (GER)
    fonts/Poppins-Regular.ttf   (neobvezno – če ga ni, ga aplikacija prenese sama)

requirements.txt:
    streamlit
    pillow
    reportlab
    numpy
"""

import io
import urllib.request
from datetime import date, timedelta
from pathlib import Path

import numpy as np
import streamlit as st
from PIL import Image, ImageDraw, ImageFont
from reportlab.lib.pagesizes import A4
from reportlab.lib.units import mm
from reportlab.lib.utils import ImageReader
from reportlab.pdfgen import canvas

# ---------------------------------------------------------------------------
# Nastavitve
# ---------------------------------------------------------------------------
BASE_DIR = Path(__file__).parent
FONT_DIR = BASE_DIR / "fonts"
FONT_FILE = FONT_DIR / "Poppins-Regular.ttf"
FONT_URL = "https://github.com/google/fonts/raw/main/ofl/poppins/Poppins-Regular.ttf"

# Jeziki bona -> (prva stran, zadnja stran)
LANGUAGES = {
    "SLO – slovenščina": ("bon_spredaj.png", "bon_zadaj.png"),
    "ENG – angleščina": ("bon_spredaj-ENG.png", "bon_zadaj-ENG.png"),
    "ITA – italijanščina": ("bon_spredaj-ITA.png", "bon_zadaj-ITA.png"),
    "GER – nemščina": ("bon_spredaj-GER.png", "bon_zadaj-GER.png"),
}

# Barva besedila – enaka kot napisi "ZA:", "VREDNOST:" ... na bonu
TEXT_COLOR = (59, 42, 42)

# Položaji polj, izmerjeni na slovenski predlogi 21 x 9,9 cm (2000 x 905 px).
#   x      = začetek besedila (rezervna vrednost, če zaznavanje ne uspe)
#   y      = osnovna črta besedila
#   line_x0, x_end = začetek in konec črte
#   line_y = višina črte
REF_W, REF_H = 2000, 905
FIELDS = {
    "za":       {"x": 552,  "y": 498, "line_x0": 483,  "x_end": 1508, "line_y": 512},
    "vrednost": {"x": 682,  "y": 599, "line_x0": 487,  "x_end": 998,  "line_y": 613},
    "veljaven": {"x": 1333, "y": 606, "line_x0": 1093, "x_end": 1514, "line_y": 614},
    "stevilka": {"x": 755,  "y": 709, "line_x0": 487,  "x_end": 1514, "line_y": 717},
}
FONT_SIZE_REF = 34   # velikost pisave pri širini 2000 px (enaka kot napisi)
LABEL_GAP_REF = 20   # razmik med napisom (npr. "ZA:") in vpisanim besedilom
LABEL_MAX_GAP_REF = 33  # največji presledek znotraj napisa (med besedami)
BAND_TOP_REF = 55       # zaznavanje napisa: od toliko px nad črto ...
BAND_BOTTOM_REF = 4     # ... do toliko px nad črto

# A4 pokončno, bon = tretjina lista (210 x 99 mm)
PAGE_W, PAGE_H = A4
SLOT_H = PAGE_H / 3
POSITIONS = ["Zgornja tretjina", "Srednja tretjina", "Spodnja tretjina"]


# ---------------------------------------------------------------------------
# Pomožne funkcije
# ---------------------------------------------------------------------------
@st.cache_resource
def get_font_path():
    """Vrne pot do pisave Poppins (lokalno ali jo prenese)."""
    if FONT_FILE.exists() and FONT_FILE.stat().st_size > 10_000:
        return str(FONT_FILE)
    try:
        FONT_DIR.mkdir(exist_ok=True)
        with urllib.request.urlopen(FONT_URL, timeout=15) as r:
            data = r.read()
        if len(data) > 10_000:
            FONT_FILE.write_bytes(data)
            return str(FONT_FILE)
    except Exception:
        pass
    return None


def load_font(size):
    path = get_font_path()
    if path:
        return ImageFont.truetype(path, size)
    return ImageFont.load_default(size=size)


def load_template(path, uploaded=None):
    if uploaded is not None:
        return Image.open(uploaded).convert("RGB")
    if path.exists():
        return Image.open(path).convert("RGB")
    return None


def format_eur(value):
    s = f"{value:,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")
    return f"{s} €"


def detect_text_start(gray, f, sx, sy):
    """
    Poišče, kje se na predlogi konča napis (npr. "ZA:", "FOR:", "FÜR:")
    nad črto, in vrne x, kjer naj se začne vpisano besedilo.
    Tako besedilo pravilno sede na črto v vsakem jeziku.
    """
    h, w = gray.shape
    y0 = max(0, int((f["line_y"] - BAND_TOP_REF) * sy))
    y1 = int((f["line_y"] - BAND_BOTTOM_REF) * sy)
    x0 = max(0, int((f["line_x0"] - 10) * sx))
    x1 = min(w, int(f["x_end"] * sx))
    band = gray[y0:y1, x0:x1]
    dark_cols = np.where((band < 110).sum(axis=0) >= 3)[0]
    if dark_cols.size == 0:
        return None
    # Vzame samo PRVI strnjeni napis od leve (npr. "PER:", "VOUCHER NUMBER:").
    # Vse za večjo praznino (npr. rep okrasne črke iz naslova) se ignorira.
    max_gap = LABEL_MAX_GAP_REF * (w / REF_W)
    label_end = dark_cols[0]
    for c in dark_cols[1:]:
        if c - label_end > max_gap:
            break
        label_end = c
    label_end = x0 + label_end
    start = label_end + LABEL_GAP_REF * sx
    # varovalo: napis ne sme pojesti skoraj cele črte
    if start > (f["x_end"] * sx) - 60 * sx:
        return None
    return start


def fill_front(img, za, vrednost, veljaven, stevilka, auto_detect=True):
    """Na prvo stran vpiše podatke. SLO uporablja izmerjene položaje, ostali jeziki samodejno zaznavanje."""
    img = img.copy()
    gray = np.asarray(img.convert("L"))
    draw = ImageDraw.Draw(img)
    sx = img.width / REF_W
    sy = img.height / REF_H
    base_size = round(FONT_SIZE_REF * sx)

    values = {"za": za, "vrednost": vrednost, "veljaven": veljaven, "stevilka": stevilka}
    for key, text in values.items():
        if not text:
            continue
        f = FIELDS[key]
        x = (detect_text_start(gray, f, sx, sy) if auto_detect else None) or f["x"] * sx
        y, x_end = f["y"] * sy, f["x_end"] * sx
        size = base_size
        font = load_font(size)
        # Če je besedilo predolgo za črto, se pisava zmanjša
        while draw.textlength(text, font=font) > (x_end - x) and size > 14:
            size -= 2
            font = load_font(size)
        draw.text((x, y), text, font=font, fill=TEXT_COLOR, anchor="ls")
    return img


def dashed_line(c, x1, y1, x2, y2):
    c.saveState()
    c.setStrokeColorRGB(0.45, 0.45, 0.45)
    c.setLineWidth(0.6)
    c.setDash(4, 3)
    c.line(x1, y1, x2, y2)
    c.restoreState()


def draw_cut_marks(c, slot):
    """Črtkane črte za rezanje okoli bona (slot 0 = zgoraj, 1 = sredina, 2 = spodaj)."""
    y_bottom = PAGE_H - (slot + 1) * SLOT_H
    y_top = y_bottom + SLOT_H
    inset = 0.5 * mm
    # zgornji in spodnji rob bona (ob robu lista malo zamaknjeno, da se vidi)
    dashed_line(c, 0, min(y_top, PAGE_H - inset), PAGE_W, min(y_top, PAGE_H - inset))
    dashed_line(c, 0, max(y_bottom, inset), PAGE_W, max(y_bottom, inset))
    # levi in desni rob
    dashed_line(c, inset, y_bottom, inset, y_top)
    dashed_line(c, PAGE_W - inset, y_bottom, PAGE_W - inset, y_top)


def place_image(c, img, slot, rotate180=False):
    """Postavi sliko bona v izbrano tretjino A4 (210 x 99 mm), brez spreminjanja razmerja."""
    if rotate180:
        img = img.rotate(180)
    ratio = img.width / img.height
    w, h = PAGE_W, PAGE_W / ratio
    if h > SLOT_H:
        h = SLOT_H
        w = SLOT_H * ratio
    x = (PAGE_W - w) / 2
    y_base = PAGE_H - (slot + 1) * SLOT_H
    y = y_base + (SLOT_H - h) / 2
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    buf.seek(0)
    c.drawImage(ImageReader(buf), x, y, width=w, height=h)


def build_pdf(front, back, position, flip):
    """
    Stran 1: prva stran bona. Stran 2: zadnja stran točno za njo.
    - Obračanje po daljši stranici: zadnja stran je v isti tretjini lista.
    - Obračanje po krajši stranici: zadnja stran je v nasprotni tretjini, zasukana za 180°.
    """
    slot = POSITIONS.index(position)
    buf = io.BytesIO()
    c = canvas.Canvas(buf, pagesize=A4)
    c.setTitle("Darilni bon - Adria Resort Ankaran")

    place_image(c, front, slot)
    draw_cut_marks(c, slot)
    c.showPage()

    if flip == "Po daljši stranici (privzeto)":
        place_image(c, back, slot)
        draw_cut_marks(c, slot)
    else:
        back_slot = 2 - slot
        place_image(c, back, back_slot, rotate180=True)
        draw_cut_marks(c, back_slot)
    c.showPage()
    c.save()
    buf.seek(0)
    return buf.getvalue()


def to_png_bytes(img):
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


# ---------------------------------------------------------------------------
# Aplikacija
# ---------------------------------------------------------------------------
st.set_page_config(page_title="Darilni bon (by K.SKUŠEK)", page_icon="🎁", layout="centered")
st.title("🎁 Darilni bon")

jezik = st.selectbox("Jezik bona", list(LANGUAGES.keys()))
front_name, back_name = LANGUAGES[jezik]
front_path, back_path = BASE_DIR / front_name, BASE_DIR / back_name

front_up = back_up = None
if not front_path.exists() or not back_path.exists():
    st.warning(
        f"Predlogi za ta jezik nista najdeni v repozitoriju ({front_name}, {back_name}). "
        "Naložite ju na GitHub ali ju začasno naložite tukaj:"
    )
    front_up = st.file_uploader(f"Prva stran ({front_name})", type=["png", "jpg", "jpeg"], key=f"f_{front_name}")
    back_up = st.file_uploader(f"Druga stran ({back_name})", type=["png", "jpg", "jpeg"], key=f"b_{back_name}")

front_tpl = load_template(front_path, front_up)
back_tpl = load_template(back_path, back_up)

with st.form("bon_form"):
    za = st.text_input("ZA: (ime in priimek)", placeholder="npr. Adriana Ankaranova")
    col1, col2 = st.columns(2)
    with col1:
        znesek = st.number_input("VREDNOST: (€)", min_value=0.0, step=10.0, value=50.0, format="%.2f")
    with col2:
        today = date.today()
        max_date = today + timedelta(days=365)
        veljaven = st.date_input(
            "VELJAVEN DO: (največ 1 leto)",
            value=max_date,
            min_value=today,
            max_value=max_date,
            format="DD.MM.YYYY",
        )
    stevilka = st.text_input("ŠTEVILKA BONA:", placeholder="Št rez. 215676")

    with st.expander("Nastavitve tiskanja"):
        position = st.radio("Kje na listu A4 naj bo bon?", POSITIONS, horizontal=True)
        flip = st.radio(
            "Obojestranski tisk – obračanje lista",
            ["Po daljši stranici (privzeto)", "Po krajši stranici"],
            help="Večina tiskalnikov pri pokončnem A4 obrača po daljši stranici (Long edge).",
        )

    submitted = st.form_submit_button("Ustvari bon", type="primary")

if submitted:
    errors = []
    if front_tpl is None or back_tpl is None:
        errors.append(f"Manjkata predlogi bona za izbrani jezik ({front_name}, {back_name}).")
    if not za.strip():
        errors.append("Vpišite ime in priimek (ZA).")
    if znesek <= 0:
        errors.append("Vrednost mora biti večja od 0 €.")
    if not stevilka.strip():
        errors.append("Vpišite številko bona.")

    if errors:
        for e in errors:
            st.error(e)
    else:
        front = fill_front(
            front_tpl,
            za=za.strip(),
            vrednost=format_eur(znesek),
            veljaven=veljaven.strftime("%d.%m.%Y"),
            stevilka=stevilka.strip(),
            auto_detect=not jezik.startswith("SLO"),
        )
        pdf = build_pdf(front, back_tpl, position, flip)
        lang_code = jezik.split(" ")[0]
        safe_num = stevilka.strip().replace("/", "-").replace(" ", "_")
        st.session_state["bon"] = {
            "front": front,
            "back": back_tpl,
            "pdf": pdf,
            "lang": jezik,
            "name": f"darilni_bon_{safe_num}_{lang_code}",
        }

if "bon" in st.session_state:
    bon = st.session_state["bon"]
    st.success(f"Bon je pripravljen ({bon['lang']}).")
    st.subheader("Prva stran")
    st.image(bon["front"])
    st.subheader("Druga stran")
    st.image(bon["back"])

    st.download_button(
        "⬇️ Prenesi PDF za tisk (A4, obojestransko)",
        data=bon["pdf"],
        file_name=bon["name"] + ".pdf",
        mime="application/pdf",
        type="primary",
    )
    st.download_button(
        "Prenesi prvo stran kot sliko (PNG)",
        data=to_png_bytes(bon["front"]),
        file_name=bon["name"] + "_spredaj.png",
        mime="image/png",
    )
    st.info(
        "Navodila za tisk: A4 pokončno, **obojestransko**, merilo **100 % / dejanska velikost** "
        "(ne »prilagodi strani«). Nato bon odrežite po črtkani črti."
    )

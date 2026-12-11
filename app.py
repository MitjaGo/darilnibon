# -*- coding: utf-8 -*-
"""
Darilni bon – Adria Resort Ankaran
Streamlit aplikacija: vpis podatkov -> bon za obojestranski tisk na A4.

V repozitoriju naj bodo (v isti mapi kot app.py):
    bon_spredaj.png   (prva stran – "Darilni bon")
    bon_zadaj.png     (druga stran – "Resort adria ankaran")
    fonts/Poppins-Regular.ttf   (neobvezno – če ga ni, ga aplikacija prenese sama)

requirements.txt:
    streamlit
    pillow
    reportlab
"""

import io
import urllib.request
from datetime import date, timedelta
from pathlib import Path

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
FRONT_FILE = BASE_DIR / "bon_spredaj.png"
BACK_FILE = BASE_DIR / "bon_zadaj.png"
FONT_DIR = BASE_DIR / "fonts"
FONT_FILE = FONT_DIR / "Poppins-Regular.ttf"
FONT_URL = "https://github.com/google/fonts/raw/main/ofl/poppins/Poppins-Regular.ttf"

# Barva besedila – enaka kot napisi "ZA:", "VREDNOST:" ... na bonu
TEXT_COLOR = (59, 42, 42)

# Položaji polj, izmerjeni na predlogi velikosti 1748 x 1240 px.
# x = začetek besedila, y = osnovna črta besedila, x_end = konec črte
REF_W, REF_H = 1748, 1240
FIELDS = {
    "za":       {"x": 268,  "y": 688, "x_end": 1575},
    "vrednost": {"x": 440,  "y": 826, "x_end": 872},
    "veljaven": {"x": 1328, "y": 830, "x_end": 1580},
    "stevilka": {"x": 540,  "y": 968, "x_end": 1580},
}
FONT_SIZE_REF = 46  # velikost pisave pri širini 1748 px (enaka kot napisi)

# A4 pokončno, bon = zgornja polovica (210 x 148,5 mm)
PAGE_W, PAGE_H = A4
HALF_H = PAGE_H / 2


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


def load_template(path, uploaded):
    if uploaded is not None:
        return Image.open(uploaded).convert("RGB")
    if path.exists():
        return Image.open(path).convert("RGB")
    return None


def format_eur(value):
    s = f"{value:,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")
    return f"{s} €"


def fill_front(img, za, vrednost, veljaven, stevilka):
    """Na prvo stran vpiše podatke."""
    img = img.copy()
    draw = ImageDraw.Draw(img)
    sx = img.width / REF_W
    sy = img.height / REF_H
    base_size = round(FONT_SIZE_REF * sx)

    values = {"za": za, "vrednost": vrednost, "veljaven": veljaven, "stevilka": stevilka}
    for key, text in values.items():
        if not text:
            continue
        f = FIELDS[key]
        x, y, x_end = f["x"] * sx, f["y"] * sy, f["x_end"] * sx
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


def draw_cut_marks(c, top_half):
    """Črtkane črte za rezanje okoli bona."""
    y0 = HALF_H if top_half else 0
    y1 = PAGE_H if top_half else HALF_H
    cut_y = HALF_H
    # glavna črta na polovici lista
    dashed_line(c, 0, cut_y, PAGE_W, cut_y)
    # okvir bona (rob lista; viden, če tiskalnik tiska brez robov)
    inset = 0.5 * mm
    dashed_line(c, inset, y0, inset, y1)
    dashed_line(c, PAGE_W - inset, y0, PAGE_W - inset, y1)
    edge_y = (PAGE_H - inset) if top_half else inset
    dashed_line(c, 0, edge_y, PAGE_W, edge_y)
    # škarje
    c.saveState()
    c.setFillColorRGB(0.45, 0.45, 0.45)
    c.setFont("Helvetica", 7)
    label_y = cut_y - 10 if top_half else cut_y + 4
    c.drawString(8 * mm, label_y, "- - - odreži tukaj - - -")
    c.restoreState()


def place_image(c, img, top_half, rotate180=False):
    """Postavi sliko bona na zgornjo/spodnjo polovico A4, brez spreminjanja razmerja."""
    if rotate180:
        img = img.rotate(180)
    ratio = img.width / img.height
    w, h = PAGE_W, PAGE_W / ratio
    if h > HALF_H:
        h = HALF_H
        w = HALF_H * ratio
    x = (PAGE_W - w) / 2
    y_base = HALF_H if top_half else 0
    y = y_base + (HALF_H - h) / 2
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    buf.seek(0)
    c.drawImage(ImageReader(buf), x, y, width=w, height=h)


def build_pdf(front, back, position, flip):
    """
    Stran 1: prva stran bona. Stran 2: zadnja stran točno za njo.
    - Obračanje po daljši stranici: zadnja stran je na isti polovici lista.
    - Obračanje po krajši stranici: zadnja stran je na nasprotni polovici, zasukana za 180°.
    """
    top = position == "Zgornja polovica"
    buf = io.BytesIO()
    c = canvas.Canvas(buf, pagesize=A4)
    c.setTitle("Darilni bon - Adria Resort Ankaran")

    place_image(c, front, top_half=top)
    draw_cut_marks(c, top_half=top)
    c.showPage()

    if flip == "Po daljši stranici (privzeto)":
        place_image(c, back, top_half=top)
        draw_cut_marks(c, top_half=top)
    else:
        place_image(c, back, top_half=not top, rotate180=True)
        draw_cut_marks(c, top_half=not top)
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
st.set_page_config(page_title="Darilni bon – Adria Ankaran", page_icon="🎁", layout="centered")
st.title("🎁 Darilni bon – Adria Resort Ankaran")

front_up = back_up = None
if not FRONT_FILE.exists() or not BACK_FILE.exists():
    st.warning("Predlogi bona nista najdeni v repozitoriju (bon_spredaj.png, bon_zadaj.png). Naložite ju tukaj:")
    front_up = st.file_uploader("Prva stran (Darilni bon)", type=["png", "jpg", "jpeg"])
    back_up = st.file_uploader("Druga stran (Resort Adria Ankaran)", type=["png", "jpg", "jpeg"])

front_tpl = load_template(FRONT_FILE, front_up)
back_tpl = load_template(BACK_FILE, back_up)

with st.form("bon_form"):
    za = st.text_input("ZA: (ime in priimek)", placeholder="npr. Ana Novak")
    col1, col2 = st.columns(2)
    with col1:
        znesek = st.number_input("VREDNOST: (€)", min_value=0.0, step=10.0, value=50.0, format="%.2f")
    with col2:
        veljaven = st.date_input(
            "VELJAVEN DO:",
            value=date.today() + timedelta(days=365),
            min_value=date.today(),
            format="DD.MM.YYYY",
        )
    stevilka = st.text_input("ŠTEVILKA BONA:", placeholder="npr. 2026-001")

    with st.expander("Nastavitve tiskanja"):
        position = st.radio("Kje na listu A4 naj bo bon?", ["Zgornja polovica", "Spodnja polovica"], horizontal=True)
        flip = st.radio(
            "Obojestranski tisk – obračanje lista",
            ["Po daljši stranici (privzeto)", "Po krajši stranici"],
            help="Večina tiskalnikov pri pokončnem A4 obrača po daljši stranici (Long edge).",
        )

    submitted = st.form_submit_button("Ustvari bon", type="primary")

if submitted:
    errors = []
    if front_tpl is None or back_tpl is None:
        errors.append("Manjkata predlogi bona.")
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
        )
        pdf = build_pdf(front, back_tpl, position, flip)
        st.session_state["bon"] = {
            "front": front,
            "pdf": pdf,
            "name": f"darilni_bon_{stevilka.strip().replace('/', '-').replace(' ', '_')}",
        }

if "bon" in st.session_state:
    bon = st.session_state["bon"]
    st.success("Bon je pripravljen.")
    st.subheader("Prva stran")
    st.image(bon["front"])
    st.subheader("Druga stran")
    st.image(back_tpl)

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

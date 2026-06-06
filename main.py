from flask import Flask, request, send_file, render_template, jsonify
from pypdf import PdfWriter, PdfReader, Transformation, PageObject
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.platypus import SimpleDocTemplate, Paragraph
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.units import mm
from reportlab.lib.colors import HexColor
import io, os, re, math

app = Flask(__name__)
app.config['MAX_CONTENT_LENGTH'] = 50 * 1024 * 1024

FONT_DIR = os.path.join(os.path.dirname(__file__), 'fonts')
pdfmetrics.registerFont(TTFont('Body', os.path.join(FONT_DIR, 'DejaVuSerif.ttf')))
pdfmetrics.registerFont(TTFont('Body-Bold', os.path.join(FONT_DIR, 'DejaVuSerif-Bold.ttf')))
pdfmetrics.registerFont(TTFont('Body-Italic', os.path.join(FONT_DIR, 'DejaVuSerif-Italic.ttf')))

SAFFRON = HexColor('#c4622d')
INK     = HexColor('#2a1f14')
TIMING_RE = re.compile(r'(\d{1,2}:\d{2}(?::\d{2})?)')

@app.route('/')
def index():
    return render_template('index.html')


def extract_blocks(reader):
    full_text = ""
    for page in reader.pages:
        t = page.extract_text() or ""
        full_text += t + "\n"
    parts = TIMING_RE.split(full_text)
    blocks = []
    i = 0
    if parts and not TIMING_RE.fullmatch(parts[0].strip()):
        lead = parts[0].strip()
        if lead:
            blocks.append((None, lead))
        i = 1
    while i < len(parts) - 1:
        timing = parts[i].strip()
        body = parts[i+1].strip() if i+1 < len(parts) else ""
        body = re.sub(r'\s*\n\s*', ' ', body)
        body = re.sub(r'\s{2,}', ' ', body).strip()
        if body:
            blocks.append((timing, body))
        i += 2
    return blocks


def build_reflowed_pages(blocks, page_w, page_h):
    buf = io.BytesIO()
    margin = 14 * mm
    doc = SimpleDocTemplate(buf, pagesize=(page_w, page_h),
        topMargin=margin, bottomMargin=margin, leftMargin=margin, rightMargin=margin)
    timing_style = ParagraphStyle('timing', fontName='Body-Bold', fontSize=10.5,
        textColor=SAFFRON, spaceBefore=12, spaceAfter=4, leading=14)
    body_style = ParagraphStyle('body', fontName='Body', fontSize=10.5,
        textColor=INK, leading=16, spaceAfter=6, alignment=4)
    story = []
    for timing, body in blocks:
        if timing:
            story.append(Paragraph(timing, timing_style))
        safe = body.replace('&', '&amp;').replace('<', '&lt;').replace('>', '&gt;')
        story.append(Paragraph(safe, body_style))
    doc.build(story)
    buf.seek(0)
    return PdfReader(buf)


@app.route('/convert', methods=['POST'])
def convert():
    try:
        file = request.files.get('pdf')
        if not file:
            return jsonify({'error': 'No PDF uploaded'}), 400

        satsang_name = request.form.get('satsang_name', 'Satsang')
        series_num   = request.form.get('series_num', '')
        reflow       = request.form.get('reflow', 'true') == 'true'

        if series_num:
            safe = re.sub(r'[^a-zA-Z0-9]', '_', series_num)
            download_name = f"Assel_{safe}.pdf"
        else:
            safe = re.sub(r'[^a-zA-Z0-9]', '_', satsang_name)[:20]
            download_name = f"Assel_{safe}.pdf"

        data = file.read()
        reader = PdfReader(io.BytesIO(data))
        first = reader.pages[0]
        orig_w = float(first.mediabox.width)
        orig_h = float(first.mediabox.height)

        if reflow:
            blocks = extract_blocks(reader)
            if not blocks:
                return jsonify({'error': 'Could not extract text. PDF may be scanned images.'}), 400
            flow_reader = build_reflowed_pages(blocks, orig_w, orig_h)
            pages = list(flow_reader.pages)
        else:
            pages = list(reader.pages)

        page_w = orig_w
        page_h = orig_h

        # Normalize all pages to uniform size
        norm = []
        for p in pages:
            sw = float(p.mediabox.width)
            sh = float(p.mediabox.height)
            np = PageObject.create_blank_page(width=page_w, height=page_h)
            np.merge_transformed_page(
                p, Transformation().translate((page_w-sw)/2, (page_h-sh)/2), expand=False
            )
            norm.append(np)

        # Pad to multiple of 4 for booklet
        padded = math.ceil(len(norm) / 4) * 4
        while len(norm) < padded:
            norm.append(PageObject.create_blank_page(width=page_w, height=page_h))

        # BOOKLET IMPOSITION — correct order, no repeats
        # Each sheet-side has 2 pages. Print double-sided, fold in half.
        sheet_w = page_w * 2
        sheet_h = page_h
        writer = PdfWriter()

        left = 0
        right = padded - 1
        while left < right:
            # front side: [right | left]
            front = writer.add_blank_page(width=sheet_w, height=sheet_h)
            front.merge_transformed_page(norm[right], Transformation(), expand=False)
            front.merge_transformed_page(norm[left], Transformation().translate(page_w, 0), expand=False)

            # back side: [left+1 | right-1]
            back = writer.add_blank_page(width=sheet_w, height=sheet_h)
            back.merge_transformed_page(norm[left+1], Transformation(), expand=False)
            back.merge_transformed_page(norm[right-1], Transformation().translate(page_w, 0), expand=False)

            left += 2
            right -= 2

        out = io.BytesIO()
        writer.write(out)
        out.seek(0)
        return send_file(out, mimetype='application/pdf', as_attachment=True, download_name=download_name)

    except Exception as e:
        import traceback
        traceback.print_exc()
        return jsonify({'error': str(e)}), 500


if __name__ == '__main__':
    port = int(os.environ.get('PORT', 8080))
    app.run(host='0.0.0.0', port=port, debug=False)

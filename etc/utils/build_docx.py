"""
Markdown 보고서를 .docx로 변환
- 헤더, 표, 굵은글씨, 인용블록, 리스트 지원
- 한글 폰트(맑은 고딕) 자동 적용
"""
import re
from docx import Document
from docx.shared import Pt, Cm, RGBColor
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.oxml.ns import qn


def _set_korean_font(doc):
    """기본 폰트를 맑은 고딕으로 설정 (한글 보고서용)"""
    style = doc.styles['Normal']
    style.font.name = 'Malgun Gothic'
    style.font.size = Pt(10)
    # 한글 글꼴도 별도 지정
    rPr = style.element.get_or_add_rPr()
    rFonts = rPr.find(qn('w:rFonts'))
    if rFonts is None:
        rFonts = rPr.makeelement(qn('w:rFonts'), {})
        rPr.append(rFonts)
    rFonts.set(qn('w:eastAsia'), 'Malgun Gothic')


def _add_formatted_runs(paragraph, text):
    """굵은글씨(**텍스트**) 처리하여 단락에 추가"""
    parts = re.split(r'(\*\*[^*]+\*\*)', text)
    for part in parts:
        if part.startswith('**') and part.endswith('**'):
            run = paragraph.add_run(part[2:-2])
            run.bold = True
        elif part:
            paragraph.add_run(part)


def _strip_bold(text):
    """**텍스트** → 텍스트 (표 셀 정리용)"""
    return re.sub(r'\*\*(.+?)\*\*', r'\1', text)


def markdown_to_docx(md_text: str, output_path: str, title: str = None):
    """
    Markdown → DOCX 변환
    
    Args:
        md_text: Markdown 형식 문자열
        output_path: 저장할 .docx 경로
        title: 문서 최상단 제목 (선택)
    """
    doc = Document()
    _set_korean_font(doc)
    
    # 표지 제목
    if title:
        h = doc.add_heading(title, level=0)
        h.alignment = WD_ALIGN_PARAGRAPH.CENTER
    
    lines = md_text.split('\n')
    i = 0
    
    while i < len(lines):
        line = lines[i].rstrip()
        
        # 빈 줄
        if not line:
            i += 1
            continue
        
        # 헤더
        if line.startswith('# '):
            doc.add_heading(line[2:].strip(), level=1)
        elif line.startswith('## '):
            doc.add_heading(line[3:].strip(), level=2)
        elif line.startswith('### '):
            doc.add_heading(line[4:].strip(), level=3)
        elif line.startswith('#### '):
            doc.add_heading(line[5:].strip(), level=4)
        
        # 인용 블록 (요약 박스 등)
        elif line.startswith('> '):
            # 연속된 인용 블록 묶기
            quote_lines = [line[2:]]
            j = i + 1
            while j < len(lines) and lines[j].startswith('> '):
                quote_lines.append(lines[j][2:])
                j += 1
            
            p = doc.add_paragraph()
            p.paragraph_format.left_indent = Cm(0.8)
            p.paragraph_format.right_indent = Cm(0.8)
            p.paragraph_format.space_before = Pt(6)
            p.paragraph_format.space_after = Pt(6)
            run = p.add_run('\n'.join(quote_lines))
            run.italic = True
            run.font.color.rgb = RGBColor(0x44, 0x44, 0x44)
            
            i = j
            continue
        
        # 표
        elif line.startswith('|') and i + 1 < len(lines) and re.match(r'^\|[\s\-:|]+\|', lines[i+1]):
            # 표 라인 수집
            table_lines = [line]
            j = i + 1
            while j < len(lines) and lines[j].startswith('|'):
                table_lines.append(lines[j])
                j += 1
            
            # 셀 파싱 (구분선 제외)
            rows = []
            for tl in table_lines:
                if re.match(r'^\|[\s\-:|]+\|', tl):
                    continue
                cells = [c.strip() for c in tl.strip().strip('|').split('|')]
                rows.append(cells)
            
            if rows:
                ncols = max(len(r) for r in rows)
                table = doc.add_table(rows=len(rows), cols=ncols)
                table.style = 'Light Grid Accent 1'
                
                for ri, row in enumerate(rows):
                    for ci in range(ncols):
                        cell_text = _strip_bold(row[ci] if ci < len(row) else "")
                        cell = table.rows[ri].cells[ci]
                        cell.text = cell_text
                        # 헤더 행은 굵게
                        if ri == 0:
                            for paragraph in cell.paragraphs:
                                for run in paragraph.runs:
                                    run.bold = True
            
            i = j
            continue
        
        # 수평선
        elif re.match(r'^[-=*]{3,}$', line):
            p = doc.add_paragraph()
            p.paragraph_format.space_before = Pt(6)
            p.paragraph_format.space_after = Pt(6)
            run = p.add_run('─' * 50)
            run.font.color.rgb = RGBColor(0xCC, 0xCC, 0xCC)
        
        # 불릿 리스트
        elif re.match(r'^[\-\*]\s', line):
            p = doc.add_paragraph(style='List Bullet')
            _add_formatted_runs(p, line[2:])
        
        # 번호 리스트
        elif re.match(r'^\d+\.\s', line):
            p = doc.add_paragraph(style='List Number')
            _add_formatted_runs(p, re.sub(r'^\d+\.\s', '', line))
        
        # 일반 단락
        else:
            p = doc.add_paragraph()
            _add_formatted_runs(p, line)
        
        i += 1
    
    doc.save(output_path)


# 단독 실행 테스트
if __name__ == "__main__":
    sample_md = """# 테스트 보고서

> 이것은 **요약 박스**입니다.

## 1. 첫 번째 섹션

| 지수 | 측정값 | 판정 |
| --- | --- | --- |
| NDVI | **0.71** | **양호** |
| NDRE | **0.18** | **긴급** |

- 첫 번째 항목
- **굵은** 두 번째 항목

## 2. 결론

> 종합적으로 양호합니다.
"""
    markdown_to_docx(sample_md, "test_output.docx", title="테스트 문서")
    print("✅ test_output.docx 생성 완료")
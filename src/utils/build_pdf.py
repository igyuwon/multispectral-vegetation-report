"""
PDF 생성 모듈
- DOCX를 먼저 만들고 LibreOffice로 PDF 변환
- 한글/일본어 폰트 자동 처리
"""
import subprocess
import shutil
import tempfile
from pathlib import Path

from utils.build_docx import markdown_to_docx


def markdown_to_pdf(
    md_text: str,
    output_path: str,
    title: str = None,
    keep_docx: bool = False,
) -> str:
    """
    Markdown → DOCX → PDF 변환
    
    Args:
        md_text:     Markdown 형식 문자열
        output_path: 저장할 .pdf 경로
        title:       문서 최상단 제목
        keep_docx:   중간 결과물 DOCX 보존 여부
    
    Returns:
        실제 저장된 PDF 경로
    """
    output_path = Path(output_path)
    output_dir = output_path.parent
    output_dir.mkdir(parents=True, exist_ok=True)
    
    # LibreOffice 설치 확인
    soffice = shutil.which("libreoffice") or shutil.which("soffice")
    if soffice is None:
        raise RuntimeError(
            "LibreOffice가 설치되어 있지 않습니다.\n"
            "  Ubuntu/Debian: sudo apt install libreoffice\n"
            "  macOS:         brew install --cask libreoffice"
        )
    
    # 1) DOCX 먼저 생성
    docx_path = output_path.with_suffix(".docx")
    print(f"  [1/2] DOCX 생성 중...", end="", flush=True)
    markdown_to_docx(md_text=md_text, output_path=str(docx_path), title=title)
    print(" 완료")
    
    # 2) LibreOffice로 PDF 변환
    # 같은 사용자 프로필로 soffice 가 동시에 여러 개 뜨면 서로 충돌해
    # 변환이 조용히 실패하므로, 호출마다 임시 프로필 디렉터리를 따로 쓴다.
    print(f"  [2/2] PDF 변환 중...", end="", flush=True)
    profile_dir = tempfile.mkdtemp(prefix="lo_profile_")
    try:
        result = subprocess.run(
            [
                soffice,
                f"-env:UserInstallation=file://{profile_dir}",
                "--headless",
                "--convert-to", "pdf",
                "--outdir", str(output_dir),
                str(docx_path),
            ],
            capture_output=True,
            text=True,
            timeout=180,
        )
        if result.returncode != 0:
            raise RuntimeError(f"LibreOffice 변환 실패:\n{result.stderr}")
        print(" 완료")
    except subprocess.TimeoutExpired:
        raise RuntimeError("LibreOffice 변환 타임아웃 (180초 초과)")
    finally:
        shutil.rmtree(profile_dir, ignore_errors=True)
    
    # LibreOffice는 자동으로 .docx → .pdf 이름으로 저장하므로 이름 조정
    auto_pdf = output_dir / f"{docx_path.stem}.pdf"
    if auto_pdf != output_path and auto_pdf.exists():
        auto_pdf.replace(output_path)
    
    # 중간 DOCX 삭제 옵션
    if not keep_docx and docx_path.exists():
        docx_path.unlink()
    
    return str(output_path)


# ============================================================
# 단독 테스트
# ============================================================
if __name__ == "__main__":
    sample_md = """# 테스트 보고서

> 이것은 **요약 박스**입니다.

## 1. 식생 지수 현황

| 지수 | 측정값 | 판정 |
| --- | --- | --- |
| **NDVI** | **0.683** | 건강한 작물 |
| **NDRE** | **0.181** | 토양·인공물 |

## 2-1-1. ピノ・グリ-2016 (ID: 26)

| 지수 | 측정값 | 판정 |
| --- | --- | --- |
| NDVI | **0.745** | 작물 절정기 |

**필요 조치:**
- 토양 분석 실시
"""
    
    result = markdown_to_pdf(
        md_text=sample_md,
        output_path="./test_output.pdf",
        title="테스트 문서",
        keep_docx=True,
    )
    print(f"\n✅ 생성 완료: {result}")
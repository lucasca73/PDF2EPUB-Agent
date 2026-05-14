#!/usr/bin/env python3
"""
pdf_to_epub_agent.py
--------------------
Agente local com Ollama que:
  1. Lê um arquivo PDF e extrai texto + capa
  2. Usa um modelo LLM local (via Ollama) para extrair metadados
     (título, autor, edição, data de publicação)
  3. Converte o PDF em EPUB usando o Calibre (ebook-convert)
     injetando os metadados extraídos

Dependências:
  pip install ollama pypdf pdfplumber pymupdf pillow requests

Ferramentas externas:
  - Ollama rodando localmente  (https://ollama.com)
  - Calibre instalado (ebook-convert no PATH)
    macOS:  brew install --cask calibre
    Linux:  sudo apt install calibre
"""

import argparse
import json
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path
from typing import Optional

# ── dependências opcionais com mensagem amigável ─────────────────────────────
try:
    import fitz  # PyMuPDF — extração de capa
except ImportError:
    fitz = None

try:
    import pdfplumber
except ImportError:
    pdfplumber = None

try:
    import ollama as ollama_sdk
except ImportError:
    ollama_sdk = None

# ─────────────────────────────────────────────────────────────────────────────
# Configuração padrão
# ─────────────────────────────────────────────────────────────────────────────
DEFAULT_MODEL = "llama3"          # troque por qualquer modelo disponível no Ollama
TEXT_PAGES_FOR_METADATA = 5       # quantas páginas enviar ao LLM para inferir metadados
COVER_DPI = 150                   # resolução ao rasterizar a capa


# ─────────────────────────────────────────────────────────────────────────────
# 1. Extração de texto do PDF
# ─────────────────────────────────────────────────────────────────────────────
def extract_text(pdf_path: Path, max_pages: int = TEXT_PAGES_FOR_METADATA) -> str:
    """Extrai texto das primeiras `max_pages` páginas do PDF."""
    if pdfplumber:
        with pdfplumber.open(pdf_path) as pdf:
            pages = pdf.pages[:max_pages]
            return "\n\n".join(p.extract_text() or "" for p in pages)

    # fallback: pypdf
    from pypdf import PdfReader
    reader = PdfReader(pdf_path)
    texts = []
    for page in reader.pages[:max_pages]:
        texts.append(page.extract_text() or "")
    return "\n\n".join(texts)


# ─────────────────────────────────────────────────────────────────────────────
# 2. Extração de capa (primeira página como imagem)
# ─────────────────────────────────────────────────────────────────────────────
def extract_cover(pdf_path: Path, output_dir: Path) -> Optional[Path]:
    """
    Tenta extrair a imagem de capa.
    Estratégia 1: primeira imagem embedded na página 1 (capa de livros).
    Estratégia 2: rasteriza a página 1 inteira como JPEG.
    Retorna o Path da imagem ou None em caso de falha.
    """
    cover_path = output_dir / "cover.jpg"

    if fitz:
        doc = fitz.open(pdf_path)
        page = doc[0]

        # Estratégia 1: imagem embedded
        images = page.get_images(full=True)
        if images:
            xref = images[0][0]
            pix = fitz.Pixmap(doc, xref)
            if pix.n - pix.alpha > 3:
                pix = fitz.Pixmap(fitz.csRGB, pix)
            pix.save(str(cover_path))
            print(f"  [capa] Imagem embedded extraída → {cover_path.name}")
            return cover_path

        # Estratégia 2: rasterização
        mat = fitz.Matrix(COVER_DPI / 72, COVER_DPI / 72)
        pix = page.get_pixmap(matrix=mat)
        pix.save(str(cover_path))
        print(f"  [capa] Página rasterizada → {cover_path.name}")
        return cover_path

    # PyMuPDF não disponível — usa pdftoppm
    result = subprocess.run(
        ["pdftoppm", "-jpeg", "-r", str(COVER_DPI), "-f", "1", "-l", "1",
         str(pdf_path), str(output_dir / "cover")],
        capture_output=True,
    )
    if result.returncode == 0:
        candidates = sorted(output_dir.glob("cover*.jpg"))
        if candidates:
            candidates[0].rename(cover_path)
            print(f"  [capa] pdftoppm → {cover_path.name}")
            return cover_path

    print("  [capa] Não foi possível extrair a capa — prosseguindo sem ela.")
    return None


# ─────────────────────────────────────────────────────────────────────────────
# 3. Extração de metadados via LLM (Ollama)
# ─────────────────────────────────────────────────────────────────────────────
METADATA_PROMPT = """\
Você é um assistente especializado em catalogação de livros.
Analise o texto abaixo extraído das primeiras páginas de um livro em PDF
e retorne SOMENTE um objeto JSON válido com os campos:

{{
  "titulo":  "<título do livro ou null>",
  "autor":   "<nome completo do(s) autor(es) ou null>",
  "edicao":  "<número ou descrição da edição, ex: '3ª edição' ou null>",
  "data":    "<ano de publicação, ex: '2021' ou null>",
  "editora": "<nome da editora ou null>",
  "isbn":    "<ISBN-13 ou ISBN-10 se encontrado ou null>"
}}

Regras:
- Não inclua markdown, backticks, explicações nem texto fora do JSON.
- Se um campo não for identificável, use null.
- Para autor com vários nomes, junte com " & ".

TEXTO DO PDF:
\"\"\"
{text}
\"\"\"
"""


def extract_metadata_via_llm(text: str, model: str) -> dict:
    """Envia o texto ao Ollama e retorna um dict com os metadados."""
    prompt = METADATA_PROMPT.format(text=text[:6000])  # limita tokens

    print(f"  [llm] Consultando modelo '{model}' via Ollama...")

    if ollama_sdk:
        response = ollama_sdk.chat(
            model=model,
            messages=[{"role": "user", "content": prompt}],
        )
        raw = response["message"]["content"].strip()
    else:
        # fallback: chamar via subprocess
        result = subprocess.run(
            ["ollama", "run", model],
            input=prompt.encode(),
            capture_output=True,
            timeout=120,
        )
        raw = result.stdout.decode().strip()

    # limpa possível markdown que o modelo insira mesmo com instrução
    raw = re.sub(r"^```(?:json)?", "", raw, flags=re.MULTILINE)
    raw = re.sub(r"```$", "", raw, flags=re.MULTILINE).strip()

    try:
        metadata = json.loads(raw)
    except json.JSONDecodeError:
        print(f"  [llm] Resposta não é JSON válido. Tentando extração parcial...")
        metadata = _fallback_parse(raw)

    return metadata


def _fallback_parse(text: str) -> dict:
    """Tenta extrair campos individualmente se o JSON estiver malformado."""
    fields = ["titulo", "autor", "edicao", "data", "editora", "isbn"]
    result = {f: None for f in fields}
    for field in fields:
        m = re.search(rf'"{field}"\s*:\s*"([^"]+)"', text, re.IGNORECASE)
        if m:
            result[field] = m.group(1)
    return result


# ─────────────────────────────────────────────────────────────────────────────
# 4. Conversão PDF → EPUB com Calibre
# ─────────────────────────────────────────────────────────────────────────────
def convert_to_epub(
    pdf_path: Path,
    epub_path: Path,
    metadata: dict,
    cover_path: Optional[Path],
    heuristics: bool = False,
) -> bool:
    """
    Chama ebook-convert do Calibre para converter o PDF em EPUB,
    passando os metadados extraídos como flags.
    Retorna True em caso de sucesso.
    """
    if not shutil.which("ebook-convert"):
        sys.exit(
            "ERRO: 'ebook-convert' não encontrado no PATH.\n"
            "Instale o Calibre: https://calibre-ebook.com/download\n"
            "macOS: brew install --cask calibre\n"
            "Linux: sudo apt install calibre"
        )

    cmd = [
        "ebook-convert",
        str(pdf_path),
        str(epub_path),
    ]
    if heuristics:
        cmd.append("--enable-heuristics")

    def _str(val) -> str:
        return ", ".join(val) if isinstance(val, list) else str(val)

    if metadata.get("titulo"):
        cmd += ["--title", _str(metadata["titulo"])]
    if metadata.get("autor"):
        cmd += ["--authors", _str(metadata["autor"])]
    if metadata.get("data"):
        cmd += ["--pubdate", _str(metadata["data"])]
    if metadata.get("editora"):
        cmd += ["--publisher", _str(metadata["editora"])]
    if metadata.get("isbn"):
        cmd += ["--isbn", _str(metadata["isbn"])]
    if metadata.get("edicao"):
        cmd += ["--comments", f"Edição: {_str(metadata['edicao'])}"]
    if cover_path and cover_path.exists():
        cmd += ["--cover", str(cover_path)]

    print(f"\n  [calibre] Executando conversão...")
    print("  Comando:", " ".join(cmd))

    TIMEOUT = 300  # segundos

    process = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    start = time.time()
    state = {"pct": 0, "errors": []}

    def _read():
        for line in process.stdout:
            line = line.rstrip()
            if not line:
                continue
            m = re.match(r"(\d+)%", line)
            if m:
                state["pct"] = int(m.group(1))
            elif any(kw in line.lower() for kw in ("error", "erro", "traceback", "exception")) and \
                    not any(noise in line for noise in ("Syntax Warning", "Syntax Error", "Bad BBox")):
                state["errors"].append(line)

    reader = threading.Thread(target=_read, daemon=True)
    reader.start()

    while reader.is_alive():
        elapsed = int(time.time() - start)
        pct = state["pct"]
        bar = "#" * (pct // 5) + "-" * (20 - pct // 5)
        print(f"\r  [calibre] [{bar}] {pct:3d}%  {elapsed}s", end="", flush=True)
        for err in state["errors"]:
            print(f"\n  [calibre] {err}")
        state["errors"].clear()
        if elapsed > TIMEOUT:
            process.kill()
            print(f"\n  [calibre] TIMEOUT após {TIMEOUT}s — processo encerrado.")
            return False
        time.sleep(1)

    process.wait()
    elapsed = int(time.time() - start)
    pct = state["pct"]
    bar = "#" * (pct // 5) + "-" * (20 - pct // 5)
    print(f"\r  [calibre] [{bar}] {pct:3d}%  {elapsed}s")
    print()

    if process.returncode != 0:
        print(f"  [calibre] ERRO na conversão (código {process.returncode})")
        return False

    return True


# ─────────────────────────────────────────────────────────────────────────────
# Pipeline principal
# ─────────────────────────────────────────────────────────────────────────────
SUPPORTED_FORMATS = ("epub", "kfx", "azw3")


def _build_output_name(metadata: dict, fallback: Path, fmt: str) -> Path:
    title = metadata.get("titulo") or fallback.stem
    author = metadata.get("autor")
    edition = metadata.get("edicao")
    year = metadata.get("data")

    parts = [title]
    if author:
        parts.append(author)
    if edition:
        parts.append(edition)
    if year:
        parts.append(str(year))

    name = " - ".join(parts)
    name = re.sub(r'[\\/*?:"<>|]', "", name).strip()
    return fallback.parent / (name + f".{fmt}")


def run(pdf_path: Path, output_path: Optional[Path], model: str, heuristics: bool = False, fmt: str = "epub") -> None:
    if not pdf_path.exists():
        sys.exit(f"ERRO: Arquivo não encontrado: {pdf_path}")
    if pdf_path.suffix.lower() != ".pdf":
        sys.exit(f"ERRO: O arquivo deve ter extensão .pdf: {pdf_path}")
    if fmt not in SUPPORTED_FORMATS:
        sys.exit(f"ERRO: Formato '{fmt}' não suportado. Use: {', '.join(SUPPORTED_FORMATS)}")

    out_path = output_path or pdf_path.with_suffix(f".{fmt}")

    print(f"\n{'='*60}")
    print(f"  PDF → {fmt.upper()} Agent  (modelo: {model})")
    print(f"{'='*60}")
    print(f"  Entrada : {pdf_path}")
    print(f"  Saída   : {out_path}")
    print(f"{'='*60}\n")

    with tempfile.TemporaryDirectory(prefix="pdf_agent_") as tmpdir:
        tmp = Path(tmpdir)

        # ── Passo 1: extrair texto ────────────────────────────────────────
        print("► Passo 1: Extraindo texto das primeiras páginas...")
        text = extract_text(pdf_path)
        if not text.strip():
            print("  AVISO: nenhum texto extraído — o PDF pode ser escaneado.")
            print("  Metadados serão limitados; prosseguindo mesmo assim.")
        else:
            print(f"  {len(text)} caracteres extraídos.")

        # ── Passo 2: extrair capa ─────────────────────────────────────────
        print("\n► Passo 2: Extraindo capa...")
        cover_path = extract_cover(pdf_path, tmp)

        # ── Passo 3: extrair metadados via LLM ───────────────────────────
        print("\n► Passo 3: Extraindo metadados com o LLM...")
        metadata = extract_metadata_via_llm(text, model)

        print("\n  Metadados identificados:")
        for k, v in metadata.items():
            print(f"    {k:10}: {v}")

        # ── Passo 4: converter ────────────────────────────────────────────
        active_fmt = fmt
        if not output_path:
            out_path = _build_output_name(metadata, pdf_path, active_fmt)
        print(f"  Saída   : {out_path}")
        print(f"\n► Passo 4: Convertendo para {active_fmt.upper()} com Calibre...")
        ok = convert_to_epub(pdf_path, out_path, metadata, cover_path, heuristics=heuristics)

        if not ok and active_fmt == "kfx":
            print("  [fallback] KFX falhou — tentando AZW3...")
            active_fmt = "azw3"
            out_path = _build_output_name(metadata, pdf_path, active_fmt) if not output_path \
                else out_path.with_suffix(".azw3")
            print(f"  Saída   : {out_path}")
            ok = convert_to_epub(pdf_path, out_path, metadata, cover_path, heuristics=heuristics)

        # ── Resultado ─────────────────────────────────────────────────────
        print(f"\n{'='*60}")
        if ok and out_path.exists():
            size_mb = out_path.stat().st_size / 1_048_576
            print(f"  ✓ {active_fmt.upper()} gerado com sucesso!")
            print(f"  Arquivo : {out_path}")
            print(f"  Tamanho : {size_mb:.2f} MB")
        else:
            print("  ✗ Falha na conversão. Verifique os erros acima.")
        print(f"{'='*60}\n")


# ─────────────────────────────────────────────────────────────────────────────
# Entrypoint
# ─────────────────────────────────────────────────────────────────────────────
def main():
    parser = argparse.ArgumentParser(
        description="Agente Ollama: extrai metadados de PDF e converte para EPUB.",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
Exemplos:
  python pdf_to_epub_agent.py livro.pdf
  python pdf_to_epub_agent.py livro.pdf -o minha_saida.epub
  python pdf_to_epub_agent.py livro.pdf --model mistral
        """,
    )
    parser.add_argument("pdf", type=Path, help="Arquivo PDF ou pasta com PDFs")
    parser.add_argument(
        "-o", "--output", type=Path, default=None,
        help="Caminho do EPUB de saída ou pasta de destino (modo batch)",
    )
    parser.add_argument(
        "--model", default=DEFAULT_MODEL,
        help=f"Modelo Ollama a usar (padrão: {DEFAULT_MODEL})",
    )
    parser.add_argument(
        "--heuristics", action="store_true",
        help="Ativa heurísticas do Calibre (mais lento, pode travar em PDFs complexos)",
    )
    parser.add_argument(
        "--format", default="epub", choices=SUPPORTED_FORMATS, dest="fmt",
        help="Formato de saída: epub (padrão) ou kfx (requer plugin KFX Output no Calibre)",
    )
    args = parser.parse_args()

    if args.pdf.is_dir():
        pdfs = sorted(args.pdf.glob("*.pdf"))
        if not pdfs:
            sys.exit(f"ERRO: Nenhum PDF encontrado em: {args.pdf}")
        print(f"\n{len(pdfs)} PDF(s) encontrado(s) em '{args.pdf}'\n")
        failed = []
        for i, pdf in enumerate(pdfs, 1):
            print(f"[{i}/{len(pdfs)}] {pdf.name}")
            try:
                run(pdf, args.output, args.model, heuristics=args.heuristics, fmt=args.fmt)
            except SystemExit:
                failed.append(pdf.name)
        if failed:
            print(f"\n{len(failed)} falha(s): {', '.join(failed)}")
    else:
        run(args.pdf, args.output, args.model, heuristics=args.heuristics, fmt=args.fmt)


if __name__ == "__main__":
    main()
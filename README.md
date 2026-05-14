# 📚 pdf2epub — Local AI PDF Converter

> Transform your PDFs into beautiful e-books using a local LLM — no cloud, no subscriptions, no data leaving your machine.

`pdf2epub` is a command-line agent that reads your PDF, extracts metadata (title, author, edition, year) using a local Ollama model, grabs the cover image, and converts everything into a properly tagged EPUB, AZW3, or KFX file via Calibre.

---

## ✨ Features

- 🤖 **Local AI metadata extraction** — uses Ollama (llama3 or any model you have)
- 🖼️ **Automatic cover extraction** — pulls the cover image from the PDF
- 📖 **Multiple output formats** — EPUB, AZW3 (Kindle), KFX (Kindle, with fallback)
- 📂 **Batch mode** — convert an entire folder of PDFs in one command
- 🏷️ **Smart file naming** — output named after title, author, and year
- 📊 **Live progress bar** — see conversion progress in real time with elapsed time

---

## 🛠️ Requirements

### System tools

| Tool | Install |
|------|---------|
| [Python 3.9+](https://python.org) | Usually pre-installed |
| [Ollama](https://ollama.com) | `brew install ollama` |
| [Calibre](https://calibre-ebook.com) | `brew install --cask calibre` |

### Python packages

```bash
pip install ollama pypdf pdfplumber pymupdf pillow
```

Or use the built-in setup command:

```bash
pdf2epub --setup
```

---

## 🚀 Installation

**1. Clone the repo**

```bash
git clone https://github.com/youruser/pdf2epub.git
cd pdf2epub
```

**2. Install the wrapper globally (optional)**

```bash
mkdir -p ~/.local/bin ~/.local/share/pdf2epub
cp pdf_to_epub_agent.py ~/.local/share/pdf2epub/
cp pdf2epub ~/.local/bin/
chmod +x ~/.local/bin/pdf2epub
```

Make sure `~/.local/bin` is in your PATH:

```bash
echo 'export PATH="$HOME/.local/bin:$PATH"' >> ~/.zshrc && source ~/.zshrc
```

**3. Pull an Ollama model**

```bash
ollama pull llama3
```

**4. Start Ollama**

```bash
ollama serve
```

---

## 📖 Usage

### Single file

```bash
# Convert to EPUB (default)
pdf2epub book.pdf

# Convert to AZW3 (Kindle)
pdf2epub book.pdf --format azw3

# Convert to KFX (Kindle, falls back to AZW3 on error)
pdf2epub book.pdf --format kfx

# Custom output path
pdf2epub book.pdf -o ~/Books/mybook.epub

# Use a different Ollama model
pdf2epub book.pdf --model mistral
```

### Batch mode — entire folder

```bash
# Convert all PDFs in a folder
pdf2epub ~/Downloads/books/

# Batch to AZW3, save to a specific folder
pdf2epub ~/Downloads/books/ --format azw3 -o ~/Kindle/
```

### All options

```
pdf2epub <file.pdf or folder> [OPTIONS]

Options:
  -o, --output <path>      Output file or folder
  -m, --model  <name>      Ollama model to use (default: llama3)
  -f, --format <fmt>       Output format: epub, azw3, kfx (default: epub)
      --heuristics         Enable Calibre heuristics (slower, better text cleanup)
  -s, --setup              Install Python dependencies
  -h, --help               Show help
```

---

## 🔄 How it works

```
PDF file
   │
   ├─► [Step 1] Extract text from first pages (pdfplumber / pypdf)
   │
   ├─► [Step 2] Extract cover image (PyMuPDF / pdftoppm)
   │
   ├─► [Step 3] Send text to local LLM via Ollama
   │             → Returns: title, author, edition, year, publisher, ISBN
   │
   └─► [Step 4] Run Calibre (ebook-convert) with metadata + cover
                 → Output: properly tagged EPUB / AZW3 / KFX
```

---

## 💡 Tips

- **KFX format** requires the [KFX Output plugin](https://www.mobileread.com/forums/showthread.php?t=272407) in Calibre. If it fails, the tool automatically retries as AZW3.
- **Scanned PDFs** (image-only) will convert but metadata extraction may be limited since there's no text to analyze.
- **Large PDFs** can take several minutes. The live progress bar shows elapsed time so you know it's still working.
- **`--heuristics`** improves text quality but can significantly slow down or stall conversion on complex PDFs — use it only when needed.

---

## ⚠️ Known Issues & Enhancements

Issues found by static analysis of the codebase, ordered by severity:

### 🔴 High priority

- **No exception handling in `extract_text`** — if the PDF is corrupted, password-protected, or unreadable, pdfplumber/pypdf raise an unhandled exception that crashes the whole run instead of showing a friendly error and skipping the file.

- **`fitz` document is never closed** — `fitz.open(pdf_path)` in `extract_cover` leaks the file handle because `doc.close()` is never called. On large batch runs this accumulates open handles and can cause OS-level errors.

- **Ollama SDK call has no timeout** — `ollama_sdk.chat()` can hang indefinitely if the model is slow or Ollama is overloaded. Only the subprocess fallback path has a 120s timeout; the SDK path has none.

- **Batch mode ignores `-o` as output folder** — when a folder is passed as `-o` with batch mode, `out_path` is set to the folder path itself rather than a file inside it, causing Calibre to receive a directory as its output argument and fail silently.

### 🟡 Medium priority

- **Race condition on `state["errors"]`** — the reader thread appends to `state["errors"]` while the main loop clears it without a lock. Under fast output this can drop error lines or cause list mutation errors.

- **`_build_output_name` doesn't sanitize list values** — the `_str()` helper that converts LLM list responses to strings exists inside `convert_to_epub` but is not used in `_build_output_name`, so a list-typed metadata field (e.g. multiple authors) would produce a filename like `Book - ['Author A', 'Author B'] - 2021.epub`.

- **Empty filename after sanitization** — if the LLM returns a title made entirely of special characters (e.g. `???`), `re.sub` strips them all and the output filename becomes `.epub` (no stem), which most filesystems accept but is invisible on macOS/Linux.

- **Bash wrapper does not forward `--heuristics`** — the `--heuristics` flag is accepted by the Python script but the bash wrapper (`pdf2epub`) never passes it through to `python3`, so `pdf2epub book.pdf --heuristics` silently has no effect.

### 🟢 Low priority

- **`ollama_sdk` subprocess fallback ignores return code** — if `ollama run` exits with an error, `result.stdout` is empty and the JSON parse fails, falling through to `_fallback_parse` which returns all-null metadata with no indication that Ollama itself crashed.

- **`check_model_available` in bash uses prefix matching** — `grep -q "^${model}"` matches any model whose name starts with the given string (e.g. `llama3` would match `llama3.2`), potentially skipping a needed pull.

- **No batch resume** — if a batch run of 50 PDFs fails at #30, rerunning starts from scratch. There is no skip-if-output-exists logic, so already-converted files get reprocessed.

- **Conversion timeout is hardcoded** — `TIMEOUT = 300` is buried inside `convert_to_epub` with no CLI flag to adjust it. Large PDFs on slow machines will always hit the 5-minute limit with no way to extend it without editing the source.

---

## 🔭 Future Work

Ideas for viable next steps, roughly ordered by impact:

### 🔍 Better metadata accuracy
- **OCR support** — for scanned PDFs, run Tesseract or similar before sending text to the LLM, dramatically improving metadata extraction on image-only books
- **Metadata verification via Open Library / Google Books API** — after LLM extraction, cross-check ISBN/title against a public database and auto-correct mismatches
- **Multi-page sampling** — currently only the first N pages are sent; smarter sampling (e.g. also check last pages for ISBN/colophon) would improve accuracy

### 📦 Output & format improvements
- **MOBI output** — add `.mobi` as a supported format for older Kindle devices
- **CBZ output** — for illustrated/comic PDFs, render each page as an image and pack as CBZ
- **Split large EPUBs** — automatically split books over a configurable size threshold into parts

### 🖥️ Interface & usability
- **Interactive TUI** — a terminal UI (using `rich` or `textual`) where you can review and edit extracted metadata before conversion
- **Watch mode** — monitor a folder and automatically convert new PDFs as they appear (`pdf2epub --watch ~/Downloads/`)
- **Progress notifications** — send a macOS/Linux desktop notification when a long conversion finishes
- **Config file** — support a `~/.pdf2epub.toml` for setting default model, format, output folder, and timeout without flags every time

### 🤖 AI enhancements
- **Genre & subject tagging** — ask the LLM to also classify the book genre and inject as EPUB subject tags, improving library organization
- **Chapter detection** — extract the table of contents from the PDF and inject it as proper EPUB navigation, making chapter jumping work on e-readers
- **Summary generation** — optionally generate a short book description using the LLM and inject it as the EPUB description metadata
- **Multi-model fallback** — if the primary model fails or times out, automatically retry with a smaller/faster model

### ☁️ Integration
- **Calibre library sync** — after conversion, optionally add the book directly to a local Calibre library via `calibredb`
- **Send to Kindle** — after conversion, send the AZW3/KFX directly to a Kindle device via USB or the Send-to-Kindle email service
- **Google Drive / Dropbox input** — accept a shared cloud link as input instead of a local file path

---

## 🧩 Dependencies

| Package | Purpose |
|---------|---------|
| `pdfplumber` | Text extraction (primary) |
| `pypdf` | Text extraction (fallback) |
| `pymupdf` | Cover image extraction |
| `pillow` | Image processing |
| `ollama` | LLM SDK for Ollama |

---

## 📄 License

MIT

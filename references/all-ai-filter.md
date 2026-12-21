# Universal AI Human Filter - Multi-Medium QA Reference (v7.0.0)

Consult this reference when auditing or refining non-prose deliverables (Office/PDF, slides, UI/visual designs, AI images, translations) or running a deep epistemic and logic gate before final handoff.

## 1. Prose Quality Bar (5-Dimension Gate)

Before approving prose, check five dimensions (revise any dimension scoring weak):

- **Directness:** Opens with the decision, fact, or answer; zero throat-clearing or staged run-ups.
- **Rhythm:** Varied sentence lengths, no repeated starter runs, no 120+ word walls of text.
- **Trust:** Zero invented numbers, anecdotes, or unnamed *"experts/studies"*; exact fidelity to source tokens.
- **Authenticity:** Sounds like a real domain peer in the target register or dialect (MSA, Gulf/Kuwaiti, Egyptian, Levantine, or English).
- **Density:** Every sentence carries concrete meaning; passes the portability test (cannot be pasted unchanged into a stranger's document).

## 2. Office, PDF, and Slide Deliverables (Pixel-First QA)

Never approve `.docx`, `.pptx`, `.xlsx`, or `.pdf` files from code or XML inspection alone. Render and inspect actual output whenever tools allow.

### Word (.docx) and PDF
- **No AI formatting residue:** Strip stray markdown (`**`, `###`, `---`), raw placeholders (`[TBD]`, `[Insert Name]`, `[XX]%`), and decorative emoji or arrow prefixes in headings.
- **Arabic RTL across all OOXML layers:** Confirm RTL direction on document defaults, sections, paragraphs, runs, and tables; protect embedded LTR spans (IBANs, version numbers, URLs, English codes, brackets) from bidi reversal. Note that LibreOffice headless previews can render RTL tables differently from Microsoft Word, so verify table column order and cell padding explicitly.
- **Pagination and hierarchy:** Prevent orphaned headings, awkward page splits across short tables, and repetitive `**Label:** sentence` bullet walls.

### PowerPoint (.pptx) and Presentations
- **Action Titles and Ghost Deck Test:** Replace generic AI headers (*"Overview"*, *"Key Takeaways"*, *"Summary"*) with takeaway titles stating the actual finding. Reading the slide titles alone should tell the full story logically.
- **One Exhibit per Slide and Visual Breathing Room:** Avoid cramming multiple competing charts or dense paragraphs onto one slide; keep bullets crisp and parallel, vary slide layouts, and inspect rendered slide images (`soffice` + `pdftoppm`) for text overflow, clipped labels, or overlapping shapes.
- **Narrative-to-Data Reconciliation:** Confirm every KPI card, chart value, and table total matches the executive summary and body text.

### Excel (.xlsx) and Spreadsheets
- **Formula and Recalculation Integrity:** Recalculate formulas and verify zero `#REF!`, `#DIV/0!`, `#VALUE!`, `#NAME?`, or `#N/A` errors; totals and percentages must use dynamic formulas rather than hardcoded estimates.
- **Human Business Labels and RTL:** Fix literal English-to-Arabic translation artifacts in headers and tabs, apply clear number/currency formatting, and enable RTL sheet view on Arabic workbooks.

## 3. UI and Visual Design Anti-Slop

- **Eliminate generic AI templates:** Reject predictable purple/neon gradients, monotonous identical 3-column icon cards, low-contrast pastel badges, and unstyled default typography.
- **Hierarchy and squint test:** Ensure primary actions, headlines, and key figures stand out immediately above the fold without z-index collisions, clipped text, or cramped spacing.
- **Polish without scope drift:** Tighten alignment, padding, typography scale, contrast (WCAG readability), and RTL mirroring across desktop and mobile viewports without smuggling an unrequested redesign into a refinement pass.

## 4. AI Images and Brand Consistency

Inspect the actual rendered image pixels before presenting:

- **Anatomy, geometry, and realism:** Check hands/fingers, eyes, teeth, ears, hairlines, straight architectural lines, reflections, shadows, and objects resting on surfaces for extra/fused parts, warping, or floating artifacts.
- **Brand and tone coherence:** Match intended mood, lighting, and brand palette; remove waxy AI sheen or synthetic background clutter when realism is expected.
- **Arabic typography inside images:** Verify right-to-left order, connected Arabic letters, accurate dots/spelling, and crisp foreground-background contrast. If the image generator garbles Arabic text, regenerate cleanly or render text programmatically as a sharp overlay.

## 5. Translation Naturalness Priority

Follow strict priority order: **1. Semantic accuracy -> 2. Natural target-language tone -> 3. Cultural fit -> 4. Terminology consistency**.

- Strip literal English-to-Arabic or Arabic-to-English calques and stiff passive constructions.
- Preserve immutable tokens verbatim (Civil IDs, IBANs, dates, currencies, URLs, proper nouns, legal/official identifiers).
- Explicitly flag untranslatable idioms or genuine ambiguity with `تنبيه:` / `Note:` instead of hiding it.

## 6. Epistemic Grounding, Logic, and Anti-Hallucination Gate

Run on every deliverable before final delivery:

- **Separate epistemic layers:**
  - *Established:* Directly grounded in user input or fresh tool/file output.
  - *Inferred:* Logical deduction from established facts (state the reasoning clearly).
  - *Speculative:* Estimate, forecast, or assumption (qualify explicitly; never present as fact).
- **External-signal rule:** Never validate citations, statistics, URLs, or dates from model memory alone. Verify against primary sources/tools or remove unsupported claims.
- **Adversarial self-check (Anti-Sycophancy):** Test the weakest assumption or highest-risk claim in the deliverable, check for internal contradictions across numbers/dates/conclusions, and apply the **Verification Before Completion** rule (never claim a check passed unless it actually ran).

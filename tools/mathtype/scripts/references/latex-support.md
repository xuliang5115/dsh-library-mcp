# LaTeX support

MathType 7's LaTeX translator is broad but not complete. The table below records
what was **measured** by writing each construct with `MTSetEqnFromLangStr` and
reading it back with `MTGetLangStrFromEqn` — a round trip proves both that the
command was understood and that MathType produced real equation structure, not
literal text.

All 36 constructs below returned status `0` on write and on read-back.

## Verified to round-trip

| Group | Constructs |
|---|---|
| Fractions & roots | `\frac{}{}`, `\sqrt{}`, `\sqrt[3]{}` |
| Integrals & sums | `\int_{a}^{b}`, `\iint`, `\sum_{i=1}^{n}`, `\prod`, `\bigcup_{i}` |
| Limits | `\lim_{n\to\infty}` |
| Cases & arrays | `\begin{cases}…\end{cases}`, `\begin{array}{l}…\end{array}` |
| Matrices | `\begin{matrix}`, `\begin{pmatrix}` |
| Accents | `\hat{}`, `\tilde{}`, `\bar{}`, `\vec{}`, `\widehat{}`, `\overline{}`, `\overrightarrow{}` |
| Derivatives | `f'`, `f''`, `\frac{\partial^2 u}{\partial x^2}` |
| Greek | `\alpha`…`\omega`, `\varepsilon`, `\Gamma`…`\Omega` |
| Operators | `\pm \mp \times \div \cdot \leq \geq \neq \approx \equiv \sim \propto \in \subset \cup \cap \emptyset \forall \exists` |
| Arrows | `\to`, `\Rightarrow`, `\Leftrightarrow` |
| Alphabets | `\mathcal{}`, `\mathbb{}`, `\mathrm{}` |
| Text | `\text{…}`, `\ln x`, `\exp y`, `\max z` |
| Structure | `\binom{n}{k}`, `\left|x\right|`, `\left\|y\right\|` |
| Spacing | `\ `, `\,`, `\;`, `\quad`, `\qquad` |
| Misc | `\tag{7}`, `\cdots`, subscripts like `x_{0.975}`, `\alpha_{\mathrm{max}}` |

Because the round trip is verified, `verify_docx.py` can flag a construct that
did **not** translate: read the object back as MathML (`MTGetLangStrFromEqn` with
language `2`) and look for a stray backslash inside an `mtext` node. A raw `\` in
MathML means MathType treated the command as literal text.

## Deliberate normalisations

The converter repairs a small number of artefacts that Word introduced when the
placeholder was authored. These are command-boundary fixes, never content
changes:

| Input artefact | Cause | Repair |
|---|---|---|
| `\qquadz` | Word dropped the space after `\qquad` at a line wrap | `\qquad z` |
| `\quadx` | same | `\quad x` |
| `\enspace`/`\thinspace` fused to a letter | same | space inserted |
| U+000B inside the body | a manual line break inside the run | removed from the LaTeX copy |
| `\[6pt]` | a `\\[6pt]` row break flattened by Word | `\\` |
| runs of spaces/tabs | Word layout | collapsed to one space |

`\widetilde` is understood by MathType but is **not** accepted by every Word
placeholder template; `\tilde` is the safer spelling if a document shows a
failure.

## When a construct fails

1. **Read the object back.** The report's `roundtrip` field shows what MathType
   actually stored. A body that comes back truncated or with `\` intact points at
   the specific command.
2. **Substitute.** Most failures are a missing `{}` around an argument, or a
   command Word mangled. `--overrides fixes.json` replaces one equation by label
   without touching the rest:

   ```json
   { "34c": "\\begin{array}{l} ... \\end{array}" }
   ```

3. **Split long equations.** A body wider than the text column renders correctly
   but overflows the margin. Split it into an `array`/`aligned` construction rather
   than shrinking the font — the number and the reference stay attached.

## What this skill does not do

- **Author** mathematics. It converts existing LaTeX placeholders; it does not
  design equations or validate their meaning.
- **Convert MathType → LaTeX** for reading. The SDK can do it (`get_text`), and
  `mt_sdk.MathTypeSDK.get_text` is available, but no script here exposes a batch
  mode for it.
- **Produce OMML.** Word's built-in equation format is the *other* direction.
- **Run on macOS or Linux.** COM and OLE have no portable equivalent.

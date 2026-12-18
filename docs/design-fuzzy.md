# Fuzzy matching

`-fuzzy` matches basenames; `-fuzzypath` matches complete paths. Their `-i` variants always
fold case. These predicates share one matching library; no installed programs are invoked.

`--fuzzy` supplies `auto:2` defaults for unqualified fuzzy predicates. `--fuzzy=MODEL[:PARAM]`
selects another default, and the last global wins regardless of its position. An attached
predicate setting, such as `-fuzzy:auto:1 yellow`, overrides that global. The flag selects matching
behavior; it does not create a predicate. Without the global, existing unqualified predicates
retain their historical `fzf` behavior.

## Weighted auto presets

Auto uses weighted unrestricted Damerau-Levenshtein distance. Insertions, removals, ordinary
substitutions, and adjacent swaps each cost four integer units. A substitution within the `y`/`z`
class (or `Y`/`Z`) costs one. Canonical diacritic variants whose decomposition has the same base
and only trailing combining marks also cost one. Canonical equivalents cost zero. Case folds
cost zero only when case-insensitive matching applies. This is a small, deterministic similarity
policy, not a keyboard-layout detector, transliterator, or general visual-confusable table.

For the longer normalized Unicode scalar length `L`, levels 1, 2, and 3 allow respectively
`max(1, floor(2L/3))`, `max(1, floor(4L/3))`, and `max(1, 2L)` cost units. These correspond to
approximately one ordinary edit per six, three, or two characters. Increasing the level never
removes an accepted pair. The one-unit minimum permits a similar one-character variation while
rejecting an arbitrary replacement. Empty matches only empty.

Accepted pairs score `round(100 * (1 - distance/(4L)))`; other pairs have no score and fail the
predicate. This makes acceptance and scoring symmetric. For example, balanced `yellow` matches
`yello` at 83%, `zellow` at 96%, and `yellwo` at 83%. `y` matches `z` at 75%; `a` does not match
`b`. `tmh` is an abbreviation of `the_main_header.h`, so use `fzf` or `sequence` for that task.

The dynamic program retains earlier rows for unrestricted swaps, including insertion around a
previously swapped character. Cheap substitutions can be composed with swaps. Storage is banded
by the accepted insertion/deletion budget; equal ends are removed before retaining rows, while
budgets and percentages keep the original length. Worst-case time and space remain quadratic
for long unrelated strings at proportional tolerance. Typical filename matching uses short strings.
An independent shortest-path edit graph checks the weighted recurrence on short strings.

## UTF-8 and Unicode

UTF-8 remains the input, output, and normalized working-text encoding. A boundary index lets the
matching algorithms compare complete UTF-8 character spans, rather than individual bytes. Unicode
properties and normalization use the existing utf8proc dependency. Its normalization adapter uses
transient scalar buffers as required by its API; the matcher does not retain a UTF-16/32 text copy.

All models use canonical NFC normalization. Case-insensitive matching uses full, locale-independent
Unicode case folding, including expansions such as sharp s to `ss`. Smart-case for fuzzy patterns
recognizes uppercase and titlecase Unicode letters. Original character boundaries retain the word
start bonuses even when case folding expands a character. Scores, edits, and shingles count
normalized Unicode scalars, not bytes or grapheme clusters; this distinction matters for emoji
sequences and combining marks that NFC cannot compose.

Invalid UTF-8 filename bytes are opaque and match only the identical invalid byte. They never
match a fragment of a valid UTF-8 character or the replacement character. Matching does not change
the filesystem name or rendered output. `--unicode` is not required to obtain correct fuzzy matching.

## Existing models

`fzf` retains its extended-query operators and scored subsequences. `sequence` is a literal
subsequence, `levenshtein` (alias `edit`) is classic edit similarity without swaps, and `shingles`
is character-bigram Jaccard similarity. Existing ASCII scores and explicit model semantics remain
stable. `MODEL:PCT%` selects a quality threshold for these models; `auto:LEVEL` selects a tolerance
preset instead. `:PCT%` keeps its historical `fzf` shorthand. Unicode fixes intentionally change
previous byte-based results.

Ranking and `-top` require the same model, auto level, and quality threshold on every contributing
predicate. Mixed models remain usable as boolean filters. The scope is CLI matching: no fzf
compatibility mode or interactive application is added.

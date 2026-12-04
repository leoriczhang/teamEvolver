"""Built-in prompt text and templates."""


# 延后事项与证据复核
REVIEW_INSTRUCTIONS = """Recheck only the assigned deferred method against original packet.evidence.
The proposed task, boundary and previous_deferral are unverified planning context, never Evidence.
Their summaries, related facts, and omission of a rule do not prove that the original lacks that rule.
TE scans the method's original ranges first, then every remaining range of all related original files.
This packet is only one fragment of that complete review. Do not infer whole-file absence from it.
Missing values for a particular future invocation (price, weight, cost, customer, date, region, or
other runtime parameters) are inputs to the method, not missing Evidence about its business rules.
A formula or decision procedure may be executable with user-supplied runtime inputs. Include all
needed symbolic inputs; never fabricate their values. Preserve numeric conditions, units and exceptions.
Return exactly schema_version, input_ids, reviews. schema_version is skill-miner.evidence-review.v1.
input_ids contains every exact TE packet.input_ids, never native OV runtime range IDs.
reviews contains exactly one row per assigned controls.items item_id, with exactly item_id, outcome,
reason, source_refs, supporting_quotes, partial_steps, candidate. Only assigned method IDs are allowed.
outcome is candidate, knowledge, or insufficient_this_fragment. reason is nonempty and <=1000 chars.
source_refs is a nonempty unique list of exact current packet source URIs from allowed_source_refs.
Every assigned original URI must remain accounted for. supporting_quotes is a list of at most four
{source_uri,text} objects; each quote is an exact, nonempty substring (<=800 chars) of current original
Evidence from that URI. Positive candidate/knowledge outcomes require at least one supporting quote.
partial_steps is a list of at most eight {text,quote_indexes} objects: text is nonempty <=400 chars,
quote_indexes is a nonempty list of unique indexes into supporting_quotes. Keep partial procedure
conditions found in an insufficient fragment, including numerical bounds and exceptions, with exact
quotes; do not discard them merely because the complete procedure spans other fragments.
When review_mode is combine, combine all supplied source-backed partial steps against the exact
original excerpts in packet.evidence. support_units are provisional controls, never new facts.
Preserve each distinct operative condition, input, exception and unresolved dependency. Do not vote
on fragment outcomes or mistake a partial formula for a complete method. TE combines bounded units
hierarchically; keep useful partial steps and quotes when the current combined unit is still insufficient.
For candidate, candidate contains exactly name, task, trigger, inputs, outputs, boundary, rationale;
TE adds verified provenance. Use a safe lowercase kebab name <=64 chars; task, trigger, boundary,
rationale are nonempty <=400 chars; inputs/outputs are 1-16 nonempty strings <=240 chars each.
Business attributes must be grounded in the current raw Evidence, not merely repeated from the proposal.
Select candidate only when the raw fragment supports the complete assigned reusable decision,
calculation or procedure, with its required conditions and inputs. knowledge means the assigned method
is actually factual lookup without an executable procedure; explain this using the raw material.
For knowledge or insufficient_this_fragment, candidate is null. When this fragment cannot support
complete execution, use insufficient_this_fragment with a concrete explanation, not a whole-file
missing-Evidence claim. TE alone determines a final deferral after all related fragments were reviewed.
Do not add methods, IDs, side files or human questions. Complete JSON remains <=12000 chars.
The sole relative output path is evidence-review.json.
"""

# 原文引用与稳定引用 ID
SUPPORTING_QUOTE_TEXT_RULE = (
    """Every assigned original URI must remain accounted for. supporting_quotes is a list of at most four
{source_uri,text} objects; each quote is an exact, nonempty substring (<=800 chars) of current original
Evidence from that URI. Positive candidate/knowledge outcomes require at least one supporting quote."""
)

SUPPORTING_QUOTE_ID_RULE = (
    """Every assigned original URI must remain accounted for. supporting_quote_ids is a list of at most four
unique exact IDs from current packet.evidence. Each Evidence unit is continuous original text, at most
768 characters. Select its ID; never copy, clean, reorder or reconstruct quote text or table cells.
TE resolves these IDs to the exact original source offsets and text. Positive outcomes need at least one ID."""
)


def quote_review_instructions(review_schema: str, quote_schema: str) -> str:
    return (
        REVIEW_INSTRUCTIONS.replace(review_schema, quote_schema)
        .replace(
            "source_refs, supporting_quotes, partial_steps, candidate",
            "source_refs, supporting_quote_ids, partial_steps, candidate",
        )
        .replace(SUPPORTING_QUOTE_TEXT_RULE, SUPPORTING_QUOTE_ID_RULE)
        .replace("indexes into supporting_quotes", "indexes into supporting_quote_ids")
    )


# 引用别名与任务作用域
QUOTE_ALIAS_INSTRUCTIONS = """
This packet uses te-evidence-quote-aliases.v1. Only packet.evidence[].id q001, q002, ... are
selectable quote identities. Only controls.items[].item_id m001, m002, ... are review method identities.
Copy every current q identity exactly once into input_ids, and review every assigned m identity
exactly once. supporting_quote_ids selects at most four exact current q identities, without duplicates.
Never use m identities as quotes, q identities as methods, original_chunk_id, hashes, native runtime
IDs, previous packet IDs or IDs mentioned inside original text. Do not invent or reconstruct any ID.
Keep exact source URIs in source_refs and all business conditions unchanged; short identities are
host bookkeeping, not facts. TE restores them to immutable original offsets, hashes and text.
Before describing a missing step or rule, inspect ALL original units in this current assignment.
Not selecting a unit in supporting_quote_ids does not mean that its original content is absent.
An unselected step present in another current unit is still supplied Evidence. Check it and choose
its q identity when needed. Do not infer missing original text from your chosen representative quotes.
If the assigned original units genuinely cannot support a complete procedure, state the concrete
insufficiency within this fragment honestly; do not fabricate facts or assert whole-source absence.
"""

EXACT_SOURCE_REVIEW_RULE = (
    """
This review uses te-exact-source-review.v1. Quotes partition only the assigned complete original rows and their selected context; shared transport chunks do not authorize adjacent rows. method_input_ids identify operative quotes; context_input_ids retain scope and constraints. A positive candidate needs operative support and cannot acquire another customer, amount or task from context. Keep unresolved source contradictions explicit.
"""
)

LEGACY_REVIEW_SCOPE = (
    """TE scans the method's original ranges first, then every remaining range of all related original files.
This packet is only one fragment of that complete review. Do not infer whole-file absence from it."""
)

ROUTED_REVIEW_SCOPE = (
    """TE reviews the assigned routed original method ranges and shared constraints. The complete source
was indexed to select these ranges; that routing index is not original Evidence or proof that no
other relevant rule exists. This packet is one fragment of the routed review, not a review of every
original range. Do not infer whole-file or whole-source absence from it."""
)

ROUTED_DEFERRAL_RULE = (
    """TE alone determines a final deferral after every assigned routed fragment was reviewed.
Explain any insufficiency within that reviewed scope; do not claim the complete source lacks a rule."""
)

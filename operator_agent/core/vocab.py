"""What the engine itself knows. Registry entries may only name these, and may never loosen a floor."""

TIERS = ("act", "act_and_tell", "wait", "never")

# The strictest tier any entry may give an action; loosening one is refused.
FLOORS = {
    "contact_opted_out": "never",
    "unbacked_claim": "never",
    "send_over_frequency": "never",
    "effect_while_killed": "never",
    "price_or_discount": "wait",
    "pilot_order": "wait",
    "new_template": "wait",
    "first_message_new_segment": "wait",
    "legal_or_security_question": "wait",
    "checker_unsure": "wait",
    "colleague_opted_out": "wait",
    "unwritten_rule": "wait",
    "learned_change": "wait",
}

# Actions the engine takes for itself, whatever the job.
GRANTS = {"notify_owner": "act"}

# A change in one of these voids a draft made before it.
CONTENT_VERSIONS = ("products", "rules", "claims")

REMIND_AFTER_HOURS = 24
FOLLOW_UPS_MAX = 2
FOLLOW_UP_GAP_DAYS_MIN = 3

TRIGGERS = {
    "interview.due",
    "plan.due",
    "case.new",
    "message.in",
    "follow_up.due",
    "owner.decision",
    "order.status",
    "effect.result",
}
PROOFS = {"booking", "order", "opt_out", "handover", "refusal", "follow_ups_exhausted", "outcome"}
# What a message can mean. "forget" erases as well as stopping contact.
INTENTS = ("question", "interested", "refusal", "later", "opt_out", "forget", "other")
LATER_DAYS = 30
# Factory contract v1's states, and the two we add ourselves.
ORDER_STATES = ("queued", "discovering", "building", "testing", "deploying", "live", "failed")
ORDER_STATUSES = (*ORDER_STATES, "waiting", "late")
BRIEF_PARTS = {"cases_by_stage", "waiting_for_owner", "at_risk"}
APPROVERS = {"owner", "decision_maker"}

TOOLS = {
    "propose_draft",
    "propose_stage",
    "propose_call",
    "propose_plan",
    "propose_change",
    "propose_command",
    "propose_order",
    "propose_update",
    "read_company",
    "start_research",
}
CONTEXT_PARTS = {
    "message",
    "field_list",
    "company",
    "commitments",
    "product",
    "rules",
    "last_messages",
    "public_facts",
    "fit_signs",
    "case_lines",
    "goals",
    "forecast",
    "owner_words",
    "deal",
    "order",
    "channel",
    "claims",
    "limits",
    "answers",
}

# Parts that may be cut when a context is over its agent's budget.
MAY_SHORTEN = {"message", "last_messages", "company", "public_facts", "case_lines", "owner_words"}


def rank(tier: str) -> int:
    return TIERS.index(tier)

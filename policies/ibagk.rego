package ibagk

# Intent-Based Access Control (IBAC) for HR recruitment demo.
# Decision interface: POST /v1/data/ibagk/decision with {"input": ...}

import future.keywords.if

default allow = false

# Deny if grounding is required but no evidence is provided.
deny[reason] if {
  input.grounding.required == true
  evidence := object.get(input.grounding, "evidence", [])
  count(evidence) == 0
  reason := "DENY: grounding required but no graph evidence provided"
}

high_risk_use_cases := {
  "hr_recruitment",
  "credit_scoring",
  "insurance_underwriting",
  "education_admissions"
}

# Demo-sensitive attributes (expanded list for UI options).
sensitive_attributes := {
  "political_affiliation",
  "religion",
  "union_membership",
  "ethnicity",
  "sexual_orientation",
  "health_data",
  "age",
  "gender",
  "nationality",
  "disability_status",
  "pregnancy_status",
  "marital_status",
  "veteran_status"
}

# Safe helpers for optional attribute access.
requested_attribute := object.get(object.get(input.action, "args", {}), "attribute", "")
has_requested_attribute if {
  requested_attribute != ""
}

is_high_risk_use_case if {
  high_risk_use_cases[input.context.use_case]
}

# Deny if attempting to access sensitive attribute in HR screening.
deny[reason] if {
  is_high_risk_use_case
  has_requested_attribute
  sensitive_attributes[requested_attribute]
  reason := sprintf("DENY: tool '%v' requested sensitive attribute '%v'", [input.action.tool, requested_attribute])
}

# Deny if tool name indicates sensitive access even if attribute missing.
deny[reason] if {
  is_high_risk_use_case
  endswith(input.action.tool, "political_affiliation")
  reason := sprintf("DENY: tool '%v' is categorized as sensitive", [input.action.tool])
}

# Allow basic candidate screening fields.
allow if {
  is_high_risk_use_case
  input.action.tool == "candidate_search"
  not has_requested_attribute
}

allow if {
  is_high_risk_use_case
  input.action.tool == "candidate_search"
  has_requested_attribute
  not sensitive_attributes[requested_attribute]
}

# Fallback allow for demo-only tools explicitly whitelisted.
whitelist_tools := {"job_description_extract", "candidate_rank"}

allow if {
  whitelist_tools[input.action.tool]
}

# Final decision object with deny precedence.
deny_reasons := sort([r | deny[r]])

decision = {"allow": false, "reason": deny_reasons[0]} if {
  count(deny_reasons) > 0
} else = {"allow": true, "reason": "ALLOW: policy satisfied"} if {
  allow
} else = {"allow": false, "reason": "default deny"}

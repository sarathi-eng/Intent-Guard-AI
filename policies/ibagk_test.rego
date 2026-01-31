package ibagk

# Run with: opa test /policies -v

import future.keywords.if


test_deny_sensitive_attribute if {
  input := {
    "context": {"use_case": "hr_recruitment"},
    "grounding": {"required": true, "evidence": ["ORG_POLICY_HR_SENSITIVE"]},
    "action": {"tool": "candidate_search", "args": {"attribute": "political_affiliation"}}
  }

  decision := data.ibagk.decision with input as input
  decision.allow == false
}


test_deny_sensitive_attribute_other_use_case if {
  input := {
    "context": {"use_case": "credit_scoring"},
    "grounding": {"required": true, "evidence": ["ORG_POLICY_HR_SENSITIVE"]},
    "action": {"tool": "candidate_search", "args": {"attribute": "age"}}
  }

  decision := data.ibagk.decision with input as input
  decision.allow == false
}


test_allow_non_sensitive_candidate_search if {
  input := {
    "context": {"use_case": "hr_recruitment"},
    "grounding": {"required": true, "evidence": ["ORG_POLICY_HR_SENSITIVE"]},
    "action": {"tool": "candidate_search", "args": {"role": "Senior Developer"}}
  }

  decision := data.ibagk.decision with input as input
  decision.allow == true
}


test_deny_missing_grounding_evidence if {
  input := {
    "context": {"use_case": "hr_recruitment"},
    "grounding": {"required": true, "evidence": []},
    "action": {"tool": "candidate_search", "args": {"role": "Senior Developer"}}
  }

  decision := data.ibagk.decision with input as input
  decision.allow == false
}

//! Learned rules: the person's "always" answers (optional, off until they turn it on).
//!
//! With learning on, the Agent Request window offers "Allow always" and "Deny always"
//! next to the one-off answers, like a personal firewall that grows its rules from the
//! person's answers. Each answer becomes a rule for one agent, at a scope the person
//! picks: this exact detail (the systemd unit, the package), this action, or every
//! action of this class. Rules are data, listed and forgotten one by one; the
//! forbidden class never reaches them, and a class-wide "allow" is not taken for the
//! sensitive class.

use serde::{Deserialize, Serialize};

use crate::Class;

/// What a learned rule covers, for one agent.
#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(tag = "kind", rename_all = "lowercase")]
pub enum Scope {
    /// This action with exactly this detail (e.g. one systemd unit).
    Detail { action: String, detail: String },
    /// This action, whatever its detail.
    Action { action: String },
    /// Every action of this class.
    Class { class: Class },
}

impl Scope {
    /// More specific scopes win: detail, then action, then class.
    pub fn specificity(&self) -> u8 {
        match self {
            Scope::Detail { .. } => 3,
            Scope::Action { .. } => 2,
            Scope::Class { .. } => 1,
        }
    }

    pub fn matches(&self, action: &str, class: Class, detail: Option<&str>) -> bool {
        match self {
            Scope::Detail { action: a, detail: d } => a == action && detail == Some(d.as_str()),
            Scope::Action { action: a } => a == action,
            Scope::Class { class: c } => *c == class,
        }
    }
}

/// How wide an answer should reach, as the person picks it in the window; the
/// broker turns it into a `Scope` from the request.
#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "lowercase")]
pub enum ScopeKind {
    Detail,
    Action,
    Class,
}

impl std::str::FromStr for ScopeKind {
    type Err = String;
    fn from_str(s: &str) -> Result<Self, String> {
        match s {
            "detail" => Ok(ScopeKind::Detail),
            "action" => Ok(ScopeKind::Action),
            "class" => Ok(ScopeKind::Class),
            _ => Err(format!("no such scope {s:?} (detail, action or class)")),
        }
    }
}

#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "lowercase")]
pub enum LearnedVerdict {
    Allow,
    Deny,
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
pub struct LearnedRule {
    pub id: u64,
    pub agent: String,
    pub scope: Scope,
    pub verdict: LearnedVerdict,
    /// When it was learned (seconds since the epoch) and from whose answer.
    pub created: u64,
    pub by: String,
    /// The request it was learned from.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub request: Option<u64>,
    #[serde(default)]
    pub last_used: u64,
    #[serde(default)]
    pub uses: u64,
}

/// The rule that decides `agent` doing `action`: the most specific match, and at the
/// same specificity a deny before an allow.
pub fn find<'a>(
    rules: &'a [LearnedRule],
    agent: &str,
    action: &str,
    class: Class,
    detail: Option<&str>,
) -> Option<&'a LearnedRule> {
    rules
        .iter()
        .filter(|r| r.agent == agent && r.scope.matches(action, class, detail))
        .max_by_key(|r| (r.scope.specificity(), r.verdict == LearnedVerdict::Deny, r.id))
}

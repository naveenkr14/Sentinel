"""Central permission policy. Legacy roles remain valid on the wire."""

TRANSACTIONS_READ = "transactions:read"
TRANSACTIONS_SCORE = "transactions:score"
EVIDENCE_READ = "evidence:read"
EVIDENCE_GENERATE = "evidence:generate"
METRICS_READ = "metrics:read"
SYSTEM_READ = "system:read"
USERS_READ = "users:read"
USERS_CREATE = "users:create"
USERS_UPDATE = "users:update"
ROLES_ASSIGN = "roles:assign"
SESSIONS_REVOKE = "sessions:revoke"
SECURITY_AUDIT_READ = "security_audit:read"
SERVICE_CREDENTIALS_MANAGE = "service_credentials:manage"
CASES_CREATE = "cases:create"
CASES_READ = "cases:read"
CASES_READ_ALL = "cases:read_all"
CASES_ASSIGN = "cases:assign"
CASES_INVESTIGATE = "cases:investigate"
CASES_NOTES_ADD = "cases:notes:add"
CASES_TRANSACTIONS_LINK = "cases:transactions:link"
CASES_EVIDENCE_LINK = "cases:evidence:link"
CASES_SUBMIT_REVIEW = "cases:submit_review"
CASES_REVIEW = "cases:review"
CASES_RESOLVE = "cases:resolve"
CASES_AUDIT_READ = "cases:audit:read"

BUSINESS_READ = frozenset({TRANSACTIONS_READ, EVIDENCE_READ, METRICS_READ, SYSTEM_READ})
ANALYST = BUSINESS_READ | {TRANSACTIONS_SCORE, EVIDENCE_GENERATE}
CASE_READ = {CASES_READ, CASES_AUDIT_READ}
CASE_WORK = CASE_READ | {CASES_CREATE, CASES_NOTES_ADD, CASES_TRANSACTIONS_LINK, CASES_EVIDENCE_LINK}
CASE_SUPERVISION = CASE_WORK | {CASES_READ_ALL, CASES_ASSIGN, CASES_REVIEW, CASES_RESOLVE}
ROLE_PERMISSIONS = {
    "ADMIN": ANALYST | CASE_SUPERVISION | {USERS_READ, USERS_CREATE, USERS_UPDATE, ROLES_ASSIGN, SESSIONS_REVOKE,
                        SECURITY_AUDIT_READ, SERVICE_CREDENTIALS_MANAGE},
    "SUPERVISOR": ANALYST | CASE_SUPERVISION | {SECURITY_AUDIT_READ},
    "FRAUD_ANALYST": ANALYST | CASE_WORK | {CASES_INVESTIGATE, CASES_SUBMIT_REVIEW},
    "AUDITOR": BUSINESS_READ | CASE_READ | {SECURITY_AUDIT_READ, CASES_READ_ALL},
    "VIEWER": frozenset({TRANSACTIONS_READ, METRICS_READ, SYSTEM_READ}),
}


def effective_role(legacy_role: str, access_role: str | None) -> str:
    if legacy_role == "ANALYST":
        if access_role is None:
            return "FRAUD_ANALYST"
        if access_role in ROLE_PERMISSIONS and access_role != "ADMIN":
            return access_role
    if legacy_role == "ADMIN" and access_role is None:
        return "ADMIN"
    return ""


def permits(role: str, permission: str) -> bool:
    return permission in ROLE_PERMISSIONS.get(role, ())

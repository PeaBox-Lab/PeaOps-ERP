
HIGH_RISK_ACTIONS={'journal_post','credit_override','inventory_adjustment','supplier_match_override','role_assignment'}
INCOMPATIBLE={
 'finance:journal_create':{'finance:journal_approve'},
 'procurement:request':{'procurement:approve'},
 'admin:users':{'audit:security_review'},
}

# Permission catalog: the only permissions a role may be granted. Keep in sync
# with security/policy.py and the require_permission() calls across the API.
KNOWN_PERMISSIONS={
 'admin:company','admin:roles','admin:users',
 'audit:security_review',
 'data:approve','data:view','data:write',
 'finance:configure','finance:invoice','finance:journal_approve','finance:journal_create',
 'finance:journal_post','finance:payment','finance:post',
 'hr:approve','hr:view','hr:write',
 'integration:operate',
 'inventory:transfer','inventory:write',
 'payroll:run','payroll:view',
 'procurement:approve','procurement:request','procurement:write',
 'reports:manage','reports:run','reports:view',
 'sales:configure','sales:write',
}
# Domain wildcards (<domain>:*) a role may hold, minted only by an actor who
# already holds that domain wildcard (or super_admin:*).
KNOWN_WILDCARD_DOMAINS={'audit','data','finance','hr','integration','inventory','payroll','procurement','reports','sales'}
# Platform privileges: grantable only by a platform super admin.
PLATFORM_PERMISSIONS={'super_admin:*','admin:*'}


def _is_known_permission(permission:str)->bool:
    if permission in KNOWN_PERMISSIONS or permission in PLATFORM_PERMISSIONS:
        return True
    return permission.endswith(':*') and permission[:-2] in KNOWN_WILDCARD_DOMAINS


def validate_role_permissions(permissions:list[str],actor_permissions=None):
    """Validate a role's permission set.

    Rejects unknown permissions and incompatible combinations always. When
    ``actor_permissions`` is given (role creation/assignment by an
    authenticated user), also rejects privilege escalation: platform
    permissions require a super admin, and every granted permission must
    already be held by the actor under the normal authorize() rules — so a
    tenant admin can never mint super_admin:*, admin:*, or privileges beyond
    their own.
    """
    values=set(permissions)
    for permission in sorted(values):
        if not _is_known_permission(permission):
            raise ValueError(f'Unknown permission: {permission}')
    for permission,conflicts in INCOMPATIBLE.items():
        if permission in values and values.intersection(conflicts):raise ValueError(f'Incompatible permissions: {permission} and {sorted(values.intersection(conflicts))[0]}')
    if actor_permissions is not None:
        from app.security.rules import authorize
        actor=set(actor_permissions)
        for permission in sorted(values):
            if permission in PLATFORM_PERMISSIONS and 'super_admin:*' not in actor:
                raise PermissionError(f'Only a platform super admin may grant {permission}')
            try:
                authorize(actor,permission)
            except PermissionError as exc:
                raise PermissionError(f'Cannot grant permission not held by actor: {permission}') from exc
    return True

def require_distinct_actor(created_by:str|None,acting_user:str,action:str):
    if action in HIGH_RISK_ACTIONS and created_by and str(created_by)==str(acting_user):raise PermissionError(f'Maker-checker violation for {action}')
    return True

def require_version(expected:int,current:int):
    if expected!=current:raise ValueError(f'Stale version: expected={expected}, current={current}')
    return current+1


def require_approved_record(record, company_id:int, entity_type:str, entity_id:str, action:str):
    if record is None: raise ValueError('Approval record not found')
    if record.company_id != company_id: raise PermissionError('Approval belongs to a different company')
    if record.entity_type != entity_type or str(record.entity_id) != str(entity_id): raise ValueError('Approval does not match target entity')
    if record.action != action: raise ValueError('Approval does not authorize this action')
    if record.status != 'approved' or not record.approved_by: raise ValueError('Approval is not approved')
    return True

-- =============================================================================
-- 031: Conversations permission catalog (control 05, function-level authorization)
-- =============================================================================
-- The voice callback list (caller names and phone numbers) used to need only a login. It now
-- requires conversations:read, and adding a callback requires conversations:write.
--
-- The inbox already enforced these codes and conversations:handoff, and the default roles hold
-- them, but none was ever seeded in the catalog.
--
-- As in 029, role grants stay in DEFAULT_ROLE_PERMISSIONS (src/backend/core/policy_service.py).
-- Do NOT insert them into role_permissions: a role with any row there loses its defaults.
INSERT INTO permissions (id, code, description, domain) VALUES
    ('perm_conversations_read', 'conversations:read', 'View customer conversations and voice callback requests', 'CONVERSATIONS'),
    ('perm_conversations_write', 'conversations:write', 'Reply to customers and register voice callback requests', 'CONVERSATIONS'),
    ('perm_conversations_handoff', 'conversations:handoff', 'Take over a conversation from the AI and release it', 'CONVERSATIONS')
ON CONFLICT (code) DO NOTHING;

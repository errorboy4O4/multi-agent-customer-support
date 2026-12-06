-- 005: log.messages becomes the conversation's memory (M4 plan, decision 3). The whole
-- history is reloaded each turn, so a tool result must name the call it answers and the
-- tool that made it. `agent` records which graph node wrote the row; it is NULL for the
-- customer's own messages. The agent list must equal support.db.messages.Agent
-- (test_enums_match_check_constraints).

ALTER TABLE log.messages
    ADD COLUMN tool_call_id text,
    ADD COLUMN tool_name    text,
    ADD COLUMN agent        text
        CONSTRAINT messages_agent_check
        CHECK (agent IN ('router', 'orders', 'refunds', 'single', 'handoff', 'gate')),
    -- A tool row without its call ID can't be sent back to a provider; any other row
    -- with one is a bug.
    ADD CONSTRAINT messages_tool_call_id_check
        CHECK ((role = 'tool') = (tool_call_id IS NOT NULL));

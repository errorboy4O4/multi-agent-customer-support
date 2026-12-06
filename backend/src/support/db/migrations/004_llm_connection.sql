-- 004: a provider that can't be reached gets its own error class, `connection`
-- (M4 plan, Task 1; M1 review item 10). It is retried like a timeout (D3, D8).
-- Must equal support.llm.wrapper.ErrorClass (test_enums_match_check_constraints).

ALTER TABLE log.llm_calls DROP CONSTRAINT llm_calls_error_class_check;

ALTER TABLE log.llm_calls
    ADD CONSTRAINT llm_calls_error_class_check
    CHECK (error_class IN ('rate_limit', 'server', 'timeout', 'connection', 'tool_use_failed'));

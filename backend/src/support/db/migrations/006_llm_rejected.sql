-- 006: the live app's fallback request gets the error class `rejected` when it fails with
-- an error that isn't retried (a bad key, a bad request), so it is still logged (D8
-- addition 2; M4 review, Minor 3). Never retried.
-- Must equal support.llm.wrapper.ErrorClass (test_enums_match_check_constraints).

ALTER TABLE log.llm_calls DROP CONSTRAINT llm_calls_error_class_check;

ALTER TABLE log.llm_calls
    ADD CONSTRAINT llm_calls_error_class_check
    CHECK (error_class IN ('rate_limit', 'server', 'timeout', 'connection', 'tool_use_failed',
                           'rejected'));

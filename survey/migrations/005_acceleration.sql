-- The `gpu` column held "yes"/"no" (a usable GPU?). It now holds the type of acceleration:
-- apple, nvidia, intel, amd, other, none or unknown. Nothing is rewritten: old rows keep their
-- yes/no, and the report reads them as "yes (type not asked)" and "none". The column is the same
-- text column, so the runtime role's grants (INSERT, SELECT of day only) are unchanged.
COMMENT ON COLUMN survey_responses.gpu IS
  'type of acceleration: apple, nvidia, intel, amd, other, none, unknown (rows before 005: yes or no)';

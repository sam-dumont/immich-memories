ALTER TABLE survey_responses ADD COLUMN IF NOT EXISTS install_tier text;
ALTER TABLE survey_responses ADD COLUMN IF NOT EXISTS music_generation text;
ALTER TABLE survey_responses ADD COLUMN IF NOT EXISTS cpu_cores text;
ALTER TABLE survey_responses ADD COLUMN IF NOT EXISTS gpu text;
ALTER TABLE survey_responses ADD COLUMN IF NOT EXISTS ram text;
ALTER TABLE survey_responses ADD COLUMN IF NOT EXISTS runs_on text;

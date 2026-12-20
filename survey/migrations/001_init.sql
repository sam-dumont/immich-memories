CREATE TABLE IF NOT EXISTS survey_responses (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    day date NOT NULL,
    source text NOT NULL,
    version text,
    interface text NOT NULL,
    uses_other_interface boolean NOT NULL,
    uses_scheduler text NOT NULL,
    features text[] NOT NULL,
    liked_most text NOT NULL,
    missed_most text NOT NULL,
    hurdles text NOT NULL,
    other text NOT NULL
);

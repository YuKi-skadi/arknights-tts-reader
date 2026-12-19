-- Add raw PRTS AVG script storage (reserved for future built-in Story Theater player)
-- and decision-branch pause markers for Auto-Director mode.
ALTER TABLE story_chapters ADD COLUMN raw_wikitext TEXT NOT NULL DEFAULT '';
ALTER TABLE dialogue_lines ADD COLUMN is_decision_point INTEGER NOT NULL DEFAULT 0;

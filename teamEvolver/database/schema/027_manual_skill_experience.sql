ALTER TABLE {schema}.skill_commands DROP CONSTRAINT skill_commands_kind_check;
ALTER TABLE {schema}.skill_commands ADD CONSTRAINT skill_commands_kind_check
    CHECK (kind IN ('skill.evolve', 'skill.validate', 'skill.experience'));

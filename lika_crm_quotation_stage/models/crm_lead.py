import logging

from odoo import models

_logger = logging.getLogger(__name__)

# Exact stage name requested by the client. The lookup always runs in en_US so
# the English name resolves for users whose context language is id_ID, where
# the same stage is translated as "Proposisi".
TARGET_STAGE_NAME = 'Quotation Submit'


class CrmLead(models.Model):
    _inherit = 'crm.lead'

    def _quotation_stage_target(self):
        """Resolve the ``Quotation Submit`` stage for this opportunity.

        ``_stage_find`` searches team-scoped and global stages together with
        ``order='sequence, id'`` and ``limit=1``, so the lowest-sequence match
        wins; a team stage therefore wins only when its sequence is lower.
        Returns an empty recordset when no stage carries the exact name.
        """
        self.ensure_one()
        return self.with_context(lang='en_US')._stage_find(
            domain=[('name', '=', TARGET_STAGE_NAME)])

    def _apply_quotation_stage(self):
        """Move the opportunities to ``Quotation Submit`` after a save.

        The rule is idempotent and never moves an opportunity backwards:

        - a won stage is left untouched;
        - a stage whose sequence is greater than or equal to the target
          sequence is left untouched;
        - a missing target stage logs a warning and changes nothing.

        Returns the opportunities that were actually moved.
        """
        moved = self.browse()
        for lead in self:
            target = lead._quotation_stage_target()
            if not target:
                _logger.warning(
                    "Stage '%s' was not found for opportunity %s; the stage "
                    "was left unchanged.", TARGET_STAGE_NAME, lead.id)
                continue
            if lead.stage_id.is_won:
                continue
            if lead.stage_id and lead.stage_id.sequence >= target.sequence:
                continue
            lead.stage_id = target.id
            moved |= lead
        return moved

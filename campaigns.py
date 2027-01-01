"""The campaigns, their steps and the CSV columns."""
from typing import NamedTuple

import config


class StepConfig(NamedTuple):
    sent_col: str
    id_col: str | None
    ref_cols: tuple[str, ...]
    prev_col: str | None
    delay_hours: int
    label: str


class CampaignConfig(NamedTuple):
    prefix: str
    steps: tuple[str, ...]
    required_fields: tuple[str, ...]
    gap_days: int = config.CAMPAIGN_COOLDOWN_DAYS
    after: str | None = None  # set for the update-triggered campaign


STEPS = {
    "initial": StepConfig("InitialSent", "InitialMessageID", (), None, 0, "initial"),
    "followup": StepConfig(
        "FollowUpSent", "FollowUpMessageID", ("InitialMessageID",), "InitialSent", config.FOLLOWUP_DELAY_HOURS, "follow-up 1"
    ),
    "followup2": StepConfig(
        "FollowUp2Sent", None, ("InitialMessageID", "FollowUpMessageID"), "FollowUpSent", config.FOLLOWUP2_DELAY_HOURS, "follow-up 2"
    ),
}


CAMPAIGNS = {
    "campaign1": CampaignConfig(
        "",
        ("initial", "followup"),
        ("FirstName", "Email"),
    ),
    "campaign2": CampaignConfig(
        "C2_",
        ("initial", "followup", "followup2"),
        ("FirstName", "Email", "Company", "ContractType", "Link"),
    ),
    "campaign3": CampaignConfig(
        "C3_",
        ("initial", "followup", "followup2"),
        ("FirstName", "Email", "Link"),
    ),
    "campaign4": CampaignConfig(
        "C4_",
        ("initial", "followup"),
        ("FirstName", "Email", "Company", "ContractType", "Link", "ContractPages"),
        gap_days=config.CAMPAIGN4_COOLDOWN_DAYS,
        after="campaign3",
    ),
}


BASE_FIELDS = (
    "FirstName", "Email", "Company", "ContractType", "Link",
    "ContractPages",  # public contract pages, separated by spaces
    "Sender",         # pinned inbox address used for this contact
    "Replied",        # put anything here (e.g. yes) to stop future emails
)


FIELDNAMES = [
    *BASE_FIELDS,
    *(
        f"{cfg.prefix}{field}"
        for cfg in CAMPAIGNS.values()
        for field in (
            *(STEPS[s].sent_col for s in cfg.steps),
            *(STEPS[s].id_col for s in cfg.steps[:-1] if STEPS[s].id_col),
        )
    ),
]


def col(campaign, name):
    return f"{CAMPAIGNS[campaign].prefix}{name}"

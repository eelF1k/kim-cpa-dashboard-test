from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Final

import numpy as np
import pandas as pd

VALID_COUNTRIES: Final[frozenset[str]] = frozenset({"mx", "co", "es", "ro", "ph", "vn"})

RETENTION_CHANNELS: Final[frozenset[str]] = frozenset(
    {"sms", "email", "push", "trafficback", "push-pwa"}
)

ATTRIBUTION_UTM_SOURCES: Final[frozenset[str]] = frozenset(
    {"CPA", "google", "facebook", "tiktok", "bigo", "bing", "zalo"}
)

KEITARO_COUNTRY_FILTERS: Final[dict[str, tuple[str, str]]] = {
    "mx": ("Broker MX", "Finance MX"),
    "co": ("Broker CO", "Finance CO"),
    "es": ("Broker ES", "Finance ES"),
    "ro": ("Broker RO", "Finance RO"),
    "ph": ("Broker PH", "Finance PH"),
    "vn": ("Broker VN", "Finance VN"),
}

DEFAULT_UAH_TO_USD: Final[float] = 41.0

@dataclass(frozen=True)
class PipelineConfig:
    data_dir: Path
    uah_to_usd: float = DEFAULT_UAH_TO_USD
    output_dir: Path | None = None

def _read_csv(path: Path) -> pd.DataFrame:
    return pd.read_csv(path, sep=";")


def load_sources(cfg: PipelineConfig) -> dict[str, pd.DataFrame]:
    d = cfg.data_dir
    lead_path = next(d.glob("lead_params*.csv"))
    sources = {
        "lead_params": _read_csv(lead_path),
        "scenario_log": _read_csv(d / "scenario_log.csv"),
        "email_rates": _read_csv(d / "email_rates.csv"),
        "sms_rates": _read_csv(d / "sms_rates.csv"),
        "keitaro": _read_csv(d / "mock export keitaro.csv"),
        "affise": _read_csv(d / "mock export affise.csv"),
        "ga4": _read_csv(d / "mock export ga4_adsense.csv"),
    }
    return sources

def normalize_partner_id(value) -> str | None:
    if value is None or (isinstance(value, float) and np.isnan(value)):
        return None
    s = str(value).strip()
    if not s or s.lower() in {"nan", "(not set)", "none"}:
        return None
    if s.endswith(".0") and s.replace(".", "", 1).isdigit():
        s = s[:-2]
    return s


def build_affise_partner_id(row: pd.Series) -> str:
    if "partner_full_id" in row.index and pd.notna(row.get("partner_full_id")):
        return normalize_partner_id(row["partner_full_id"])
    pid = row.get("partner.id")
    p5 = row.get("affiliates_params5")
    if pd.isna(p5) or str(p5).strip() == "":
        p5_str = ""
    else:
        p5_str = normalize_partner_id(p5) or ""
    return f"{int(pid) if pd.notna(pid) else ''}_{p5_str}"


def parse_datetime(series: pd.Series, *, dayfirst: bool = True) -> pd.Series:
    sample = series.dropna().astype(str).head(1)
    if len(sample) and "-" in sample.iloc[0] and sample.iloc[0][4:5] == "-":
        return pd.to_datetime(series, errors="coerce")
    return pd.to_datetime(series, dayfirst=dayfirst, errors="coerce")


def rename_rate_columns(df: pd.DataFrame) -> pd.DataFrame:
    out = df.copy()
    out.columns = [
        c.replace("dt_from (>=)", "dt_from").replace("dt_to (<)", "dt_to")
        for c in out.columns
    ]
    out["dt_from"] = pd.to_datetime(out["dt_from"])
    out["dt_to"] = pd.to_datetime(out["dt_to"])
    return out

def prepare_lead_params(lp: pd.DataFrame) -> pd.DataFrame:
    df = lp.copy()
    df["country"] = df["country"].str.lower().str.strip()
    df = df[df["country"].isin(VALID_COUNTRIES)]
    df["created_at"] = parse_datetime(df["created_at"])
    df["partner_id"] = df["affid"].map(normalize_partner_id)
    df["crm_id"] = df["crm_id"].astype(str).str.strip()
    df["utm_source"] = df["utm_source"].fillna("").astype(str).str.strip()
    return df


def last_utm_before_date(
    lead: pd.DataFrame,
    crm_id: str,
    country: str,
    anchor: pd.Timestamp,
) -> tuple[str | None, str | None]:
    mask = (
        (lead["crm_id"] == crm_id)
        & (lead["country"] == country)
        & (lead["created_at"] <= anchor)
    )
    subset = lead.loc[mask].sort_values("created_at")
    if subset.empty:
        return None, None
    last = subset.iloc[-1]
    utm = last["utm_source"]
    if utm not in ATTRIBUTION_UTM_SOURCES:
        return utm, None
    if utm == "CPA":
        return utm, last["partner_id"]
    return utm, None


def attribute_events(
    events: pd.DataFrame,
    lead: pd.DataFrame,
    value_col: str,
    event_date_col: str = "event_date",
) -> pd.DataFrame:
    rows = []
    for _, ev in events.iterrows():
        utm, pid = last_utm_before_date(
            lead,
            ev["crm_id"],
            ev["country"],
            ev[event_date_col],
        )
        if utm == "CPA" and pid:
            rows.append(
                {
                    "partner_id": pid,
                    "country": ev["country"],
                    value_col: ev[value_col],
                }
            )
    if not rows:
        return pd.DataFrame(columns=["partner_id", "country", value_col])
    return pd.DataFrame(rows)

def calc_crm_metrics(lead: pd.DataFrame) -> pd.DataFrame:
    reg = (
        lead[lead["action"] == "registration"]
        .groupby(["partner_id", "country"], as_index=False)
        .size()
        .rename(columns={"size": "registrations"})
    )
    all_leads = (
        lead[lead["action"].isin(["registration", "login"])]
        .groupby(["partner_id", "country"], as_index=False)
        .size()
        .rename(columns={"size": "all_leads"})
    )
    out = pd.merge(reg, all_leads, on=["partner_id", "country"], how="outer")
    out = out[out["partner_id"].notna()]
    return out.fillna(0)


def filter_keitaro_country(df: pd.DataFrame) -> pd.DataFrame:
    parts = []
    for country, (ts_val, cg_val) in KEITARO_COUNTRY_FILTERS.items():
        chunk = df[
            (df["country"] == country)
            & (df["ts"] == ts_val)
            & (df["campaign_group"] == cg_val)
        ]
        parts.append(chunk)
    return pd.concat(parts, ignore_index=True) if parts else df.iloc[0:0]


def calc_keitaro_cpa(keitaro: pd.DataFrame) -> pd.DataFrame:
    k = keitaro.copy()
    k["country"] = k["country"].str.lower().str.strip()
    k = k[(k["country"].isin(VALID_COUNTRIES)) & (k["status"] == "sale") & (k["sub_id_4"] == "CPA")]
    k = filter_keitaro_country(k)
    k["partner_id"] = k["sub_id_5"].map(normalize_partner_id)
    agg = (
        k.groupby(["partner_id", "country"], as_index=False)
        .agg(sales=("conversion_id", "count"), revenue=("revenue", "sum"))
    )
    return agg[agg["partner_id"].notna()]


def calc_affise_cost_cpa(affise: pd.DataFrame) -> pd.DataFrame:
    a = affise.copy()
    a["country"] = a["country"].str.lower().str.strip()
    a = a[(a["country"].isin(VALID_COUNTRIES)) & (a["status"] == 1)]
    a["partner_id"] = a.apply(build_affise_partner_id, axis=1)
    agg = (
        a.groupby(["partner_id", "country"], as_index=False)["revenue"]
        .sum()
        .rename(columns={"revenue": "cost_cpa"})
    )
    return agg[agg["partner_id"].notna()]


def calc_retention_revenue(keitaro: pd.DataFrame, lead: pd.DataFrame) -> pd.DataFrame:
    k = keitaro.copy()
    k["country"] = k["country"].str.lower().str.strip()
    k["sale_date"] = parse_datetime(k["created_at"])
    k = k[
        (k["country"].isin(VALID_COUNTRIES))
        & (k["status"] == "sale")
        & (k["sub_id_4"].isin(RETENTION_CHANNELS))
    ]
    k = filter_keitaro_country(k)
    events = k[["sub_id_7", "country", "sale_date", "revenue"]].rename(
        columns={"sub_id_7": "crm_id", "sale_date": "event_date", "revenue": "value"}
    )
    events["crm_id"] = events["crm_id"].astype(str).str.strip()
    attributed = attribute_events(
        events.rename(columns={"value": "retention_revenue"}),
        lead,
        "retention_revenue",
    )
    if attributed.empty:
        return pd.DataFrame(columns=["partner_id", "country", "retention_revenue"])
    return (
        attributed.groupby(["partner_id", "country"], as_index=False)["retention_revenue"]
        .sum()
    )


def lookup_email_rate(rates: pd.DataFrame, dt: pd.Timestamp) -> float:
    row = rates[(rates["dt_from"] <= dt) & (rates["dt_to"] > dt)]
    if row.empty:
        return 0.0
    return float(row.iloc[0]["cost_usd"])


def lookup_sms_rate(rates: pd.DataFrame, country: str, dt: pd.Timestamp) -> float:
    sub = rates[rates["country"] == country]
    row = sub[(sub["dt_from"] <= dt) & (sub["dt_to"] > dt)]
    if row.empty:
        return 0.0
    return float(row.iloc[0]["cost_uah"])


def calc_communication_costs(
    lead: pd.DataFrame,
    scenario: pd.DataFrame,
    email_rates: pd.DataFrame,
    sms_rates: pd.DataFrame,
    uah_to_usd: float,
) -> tuple[pd.DataFrame, pd.DataFrame]:
    email_rates = rename_rate_columns(email_rates)
    sms_rates = rename_rate_columns(sms_rates)

    sl = scenario.copy()
    sl["date"] = parse_datetime(sl["date"], dayfirst=True)
    sl["subid"] = sl["subid"].astype(str).str.strip()

    crm_country = lead[["crm_id", "country"]].drop_duplicates()

    sl = sl.merge(crm_country, left_on="subid", right_on="crm_id", how="inner")
    sl = sl[sl["country"].isin(VALID_COUNTRIES)]

    email_events = sl[sl["action"] == "email"].copy()
    sms_events = sl[sl["action"] == "sms"].copy()

    email_events["unit_cost"] = email_events["date"].map(
        lambda d: lookup_email_rate(email_rates, d)
    )
    sms_events["unit_cost_uah"] = sms_events.apply(
        lambda r: lookup_sms_rate(sms_rates, r["country"], r["date"]),
        axis=1,
    )
    sms_events["unit_cost"] = sms_events["unit_cost_uah"] / uah_to_usd

    email_attr = attribute_events(
        email_events.rename(columns={"date": "event_date", "unit_cost": "cost_email"}),
        lead,
        "cost_email",
    )
    sms_attr = attribute_events(
        sms_events.rename(columns={"date": "event_date", "unit_cost": "cost_sms"}),
        lead,
        "cost_sms",
    )

    def _sum_cost(df: pd.DataFrame, col: str) -> pd.DataFrame:
        if df.empty:
            return pd.DataFrame(columns=["partner_id", "country", col])
        return df.groupby(["partner_id", "country"], as_index=False)[col].sum()

    return _sum_cost(email_attr, "cost_email"), _sum_cost(sms_attr, "cost_sms")


def calc_adsense_revenue(ga4: pd.DataFrame) -> pd.DataFrame:
    g = ga4.copy()
    g["country"] = g["country"].str.lower().str.strip()
    g = g[
        (g["country"].isin(VALID_COUNTRIES))
        & (g["event_name"] == "ad_impression")
    ]
    g["partner_id"] = g["aff_id"].map(normalize_partner_id)
    g = g[g["partner_id"].notna()]
    return (
        g.groupby(["partner_id", "country"], as_index=False)["total_revenue"]
        .sum()
        .rename(columns={"total_revenue": "adsense_revenue"})
    )

def safe_div(numerator, denominator):
    if denominator == 0 or pd.isna(denominator):
        return np.nan
    return numerator / denominator


def build_partner_mart(sources: dict[str, pd.DataFrame], cfg: PipelineConfig) -> pd.DataFrame:
    lead = prepare_lead_params(sources["lead_params"])

    crm = calc_crm_metrics(lead)
    keitaro_cpa = calc_keitaro_cpa(sources["keitaro"])
    affise = calc_affise_cost_cpa(sources["affise"])
    retention = calc_retention_revenue(sources["keitaro"], lead)
    cost_email, cost_sms = calc_communication_costs(
        lead,
        sources["scenario_log"],
        sources["email_rates"],
        sources["sms_rates"],
        cfg.uah_to_usd,
    )
    adsense = calc_adsense_revenue(sources["ga4"])

    keys = pd.concat(
        [
            crm[["partner_id", "country"]],
            keitaro_cpa[["partner_id", "country"]],
            affise[["partner_id", "country"]],
            retention[["partner_id", "country"]],
            cost_email[["partner_id", "country"]],
            cost_sms[["partner_id", "country"]],
            adsense[["partner_id", "country"]],
        ],
        ignore_index=True,
    ).drop_duplicates()

    mart = keys.merge(crm, on=["partner_id", "country"], how="left")
    for block in [keitaro_cpa, affise, retention, cost_email, cost_sms, adsense]:
        mart = mart.merge(block, on=["partner_id", "country"], how="left")

    numeric_cols = [
        "registrations",
        "all_leads",
        "sales",
        "revenue",
        "cost_cpa",
        "retention_revenue",
        "cost_email",
        "cost_sms",
        "adsense_revenue",
    ]
    mart[numeric_cols] = mart[numeric_cols].fillna(0)

    mart["epl"] = mart.apply(
        lambda r: safe_div(r["revenue"], r["all_leads"]), axis=1
    )
    mart["unique_pct"] = mart.apply(
        lambda r: safe_div(r["registrations"], r["all_leads"]) * 100, axis=1
    )
    mart["cr_pct"] = mart.apply(
        lambda r: safe_div(r["sales"], r["all_leads"]) * 100, axis=1
    )
    mart["profit"] = mart["revenue"] - mart["cost_cpa"]
    mart["romi_pct_new_user"] = mart.apply(
        lambda r: safe_div(r["profit"], r["cost_cpa"]) * 100, axis=1
    )

    mart["retention_cost"] = mart["cost_email"] + mart["cost_sms"]
    mart["retention_profit"] = mart["retention_revenue"] - mart["retention_cost"]
    mart["romi_pct_retention"] = mart.apply(
        lambda r: safe_div(r["retention_profit"], r["retention_cost"]) * 100,
        axis=1,
    )

    mart["revenue_tot"] = (
        mart["revenue"] + mart["retention_revenue"] + mart["adsense_revenue"]
    )
    mart["cost_tot"] = mart["cost_cpa"] + mart["retention_cost"]
    mart["profit_tot"] = mart["revenue_tot"] - mart["cost_tot"]
    mart["romi_pct_tot"] = mart.apply(
        lambda r: safe_div(r["profit_tot"], r["cost_tot"]) * 100, axis=1
    )

    col_order = [
        "partner_id",
        "country",
        "registrations",
        "all_leads",
        "epl",
        "unique_pct",
        "sales",
        "cr_pct",
        "revenue",
        "cost_cpa",
        "profit",
        "romi_pct_new_user",
        "retention_revenue",
        "cost_email",
        "cost_sms",
        "retention_cost",
        "retention_profit",
        "romi_pct_retention",
        "adsense_revenue",
        "revenue_tot",
        "cost_tot",
        "profit_tot",
        "romi_pct_tot",
    ]
    return mart[col_order].sort_values(["country", "partner_id"]).reset_index(drop=True)


def run_pipeline(cfg: PipelineConfig) -> pd.DataFrame:
    sources = load_sources(cfg)
    mart = build_partner_mart(sources, cfg)
    if cfg.output_dir:
        cfg.output_dir.mkdir(parents=True, exist_ok=True)
        out = cfg.output_dir / "partner_dashboard_mart.csv"
        mart.to_csv(out, index=False, sep=";", decimal=".", float_format="%.4f")
        print(f"Saved: {out}")
    return mart


if __name__ == "__main__":
    base = Path(__file__).resolve().parent
    config = PipelineConfig(
        data_dir=base / "Файли з даними",
        output_dir=base / "output",
        uah_to_usd=DEFAULT_UAH_TO_USD,
    )
    result = run_pipeline(config)
    pd.set_option("display.max_columns", None)
    pd.set_option("display.width", 200)
    print(result.to_string(index=False))

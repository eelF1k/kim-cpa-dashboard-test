# CPA Dashboard — KIM Affiliates (тестове завдання)

Зведення mock-даних з 7 CSV у вітрину **Partner ID × country** та метрики з ТЗ (Revenue, Cost CPA, ROMI, Retention, Adsense, TOT).

## Швидкий старт

```powershell
cd "d:\Downloads\drive-download-20260523T083830Z-3-001"
pip install -r requirements.txt
python cpa_dashboard_pipeline.py
```

Результат: `output/partner_dashboard_mart.csv`

## Структура проєкту

```
├── cpa_dashboard_pipeline.py      # ETL / розрахунки
├── requirements.txt
├── CPA_Dashboard_KIM.pbix         # Power BI
├── Файли з даними/                # 7 вхідних CSV
│   ├── lead_params.csv
│   ├── scenario_log.csv
│   ├── email_rates.csv
│   ├── sms_rates.csv
│   ├── mock export keitaro.csv
│   ├── mock export affise.csv
│   └── mock export ga4_adsense.csv
├── output/
│   └── partner_dashboard_mart.csv
```

## Джерела даних

| Файл | Роль |
|------|------|
| lead_params | CRM: registrations, leads, атрибуція utm |
| scenario_log + rates | Cost Email / SMS |
| keitaro | Sales, Revenue, Retention Revenue |
| affise | **Cost CPA** (source of truth у тесті) |
| ga4 | Adsense Revenue |

**Grain вітрини:** `partner_id` + `country` (mx, co, es, ro, ph, vn)

## Припущення (коротко)

- SMS UAH→USD: `41.0` (параметр `PipelineConfig.uah_to_usd`)
- Тариф email/SMS: дата з `scenario_log.date`
- Retention / comm costs у partner mart: лише при `utm_source = CPA`
- GA4 `(not set)` виключено
- Affise: `status = 1`, sum `revenue` як Cost CPA

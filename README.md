# CropShift

**Satellite-driven, climate-resilient crop rotation planning for any farm on Earth, with a fact-checked multilingual AI agronomist.**

CropShift uses 25 years of NASA Earth-observation data to show how the climate of a specific field has shifted. It then recommends crop rotations that fit the new conditions and explains them to farmers in their own language. Every AI explanation is checked against the underlying numbers before it is shown.

> CropShift began as our entry to the **NASA Space Apps Challenge 2026** ("Field Shift: Adapting Farms with NASA Data") and is now being developed into a global research study. It is an independent project and is **not endorsed by NASA**.

---

## Why

Climate change is moving the conditions that crops depend on. Heat extremes, rainfall timing and soil moisture are shifting faster than traditional rotation advice can adapt, and the change is fastest in the regions with the fewest agronomists per farmer. Global satellite and reanalysis data can measure this shift at any field, but the results rarely reach farmers in a usable form or in their language. Large language models could bridge that gap, but only if their advice stays faithful to the data.

## Research questions

| # | Question |
|---|----------|
| **RQ1** | How have heat, rainfall and soil moisture shifted (2001–2012 vs 2013–2025) across 24 cropland sites in 8 world regions and the main climate zones, and is the signal consistent between NASA POWER and ERA5-Land? |
| **RQ2** | Does a transparent multi-objective rotation optimiser reproduce the crops actually grown at each site (SPAM 2020 and published cropping systems)? How stable are its recommendations under a +1.5 °C / −15 % rainfall stress test? |
| **RQ3** | Does a retrieval-grounded, verifier-guarded LLM agronomist give more faithful advice than a plain LLM or single-pass RAG, and does faithfulness drop in lower-resource languages (Urdu, Swahili) compared with English, Spanish, French and Arabic? |

## What it does

1. **Climate shift.** Builds a field-level climate history from NASA POWER: maximum and minimum temperature, heat-stress days, main- and second-season rainfall, and root-zone soil wetness. Trends are tested with Mann-Kendall and Sen's slope.
2. **Crop water demand.** Estimates reference evapotranspiration with FAO-56 Penman-Monteith (falling back to Hargreaves) and computes crop demand as ETc = Kc × ET0.
3. **Land-use reality check.** Measures cropping intensity (growing-season peaks per year) from MODIS MOD13Q1 NDVI.
4. **Soil.** Uses ISRIC SoilGrids 2.0.
5. **Global crop library.** Covers 20+ crops (cereals, legumes, oilseeds, fibre, roots and tubers). Temperature and rainfall ranges come from FAO ECOCROP, and Kc values from FAO-56.
6. **Rotation optimiser.** Scores candidate rotations on climate suitability, water use, heat risk, soil health and land use. It returns a Pareto set and re-ranks it under a +1.5 °C / −15 % rainfall stress test.
7. **Multilingual AI agronomist (LangGraph).** The workflow is `collect_facts → retrieve → write → verify → rewrite → fallback`. A rule-based verifier rejects any explanation whose numbers, crops or claims do not match the computed facts. Supported languages: English, Urdu, Spanish, French, Arabic and Swahili (right-to-left for Urdu and Arabic).
8. **Report.** Produces a downloadable PDF field report.

## Architecture

```
          NASA POWER ─┐
 ORNL DAAC MODIS NDVI ─┼──► FastAPI backend ──► climate shift · ET0/ETc · cropping intensity
    ISRIC SoilGrids ──┤          │                     │
   FAO ECOCROP / FAO-56 ┘         ▼                     ▼
                       rotation optimiser ──► stress test ──► Pareto set
                                 │
                                 ▼
          LangGraph agronomist (RAG + verifier) ──► EN · UR · ES · FR · AR · SW
                                 │
                                 ▼
   Next.js frontend (map, charts, rotation explorer, RTL support) · PDF report
```

**Backend:** Python, FastAPI, Pydantic, httpx (async, cached), pymannkendall, LangGraph, reportlab
**Frontend:** Next.js, TypeScript, Tailwind CSS, shadcn/ui, MapLibre GL, Recharts
**LLM:** served through the Groq API (model configurable)

## Study sites

There are 24 cropland sites in 8 regions. Each site was verified as cropland with a MODIS NDVI seasonal cycle.

| Region | Sites |
|--------|-------|
| South Asia | Faisalabad, Hyderabad (Sindh), Chakwal (Pakistan) · Ludhiana (India) · Bogura (Bangladesh) |
| Sub-Saharan Africa | Kano (Nigeria) · Kitale (Kenya) · Lilongwe (Malawi) · Debre Zeit (Ethiopia) |
| Middle East & North Africa | Nile Delta (Egypt) · Settat (Morocco) |
| Central Asia | Fergana Valley (Uzbekistan) |
| East & Southeast Asia | North China Plain (China) · Khon Kaen (Thailand) · Mekong Delta (Vietnam) |
| North America | Iowa, Kansas (USA) · Sonora (Mexico) |
| South America | Mato Grosso (Brazil) · Pergamino (Argentina) |
| Europe & Oceania | Castilla y León (Spain) · Poltava (Ukraine) · Wagga Wagga (Australia) |

The exact coordinates and NDVI evidence are in `backend/study/sites.json`.

## Repository structure

```
cropshift/
├── backend/
│   ├── app/            FastAPI app, science modules, optimiser, agent
│   ├── study/          research scripts (RQ1–RQ3), sites.json, zone_systems.json
│   └── tests/
├── frontend/           Next.js web app
├── results/study/      generated tables, figures and summary.md
├── docs/               method notes and screenshots
├── CITATION.cff
├── LICENSE
└── README.md
```

## Quick start

### Requirements
- Python 3.11+
- Node.js 20+
- A Groq API key (only needed for the AI agronomist)

### Backend
```bash
cd backend
python -m venv .venv
# Windows: .venv\Scripts\activate   |   macOS/Linux: source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env        # then put your own key in .env — never commit it
uvicorn app.main:app --reload --port 8000
```
API docs: http://localhost:8000/docs

### Frontend
```bash
cd frontend
npm install
cp .env.example .env.local  # set NEXT_PUBLIC_API_URL=http://localhost:8000
npm run dev
```
App: http://localhost:3000

### Tests
```bash
cd backend
pip install -r requirements-dev.txt   # adds pytest + test-only deps on top of requirements.txt
pytest -q
```

## Reproducing the research study

```bash
cd backend
python -m study.run_sites        # RQ1: climate shift, cropping intensity, POWER vs ERA5-Land
python -m study.run_rotations    # RQ2: rankings, SPAM/literature agreement, stress test, ablation
python -m study.run_advisor      # RQ3: plain LLM vs RAG vs verifier agent in 6 languages
python -m study.make_summary     # tables, figures and results/study/summary.md
```
All numbers reported in the paper come from `results/study/`. Downloaded data is cached so that runs can be repeated, and each script writes the data versions and access dates it used.

## Results

Results will be added after the global study is complete. See `results/study/summary.md`.

## Data sources

| Data | Use | Source |
|------|-----|--------|
| NASA POWER (daily, AG community) | temperature, rainfall, radiation, humidity, wind, root-zone wetness | NASA Langley Research Center POWER Project |
| MODIS MOD13Q1 v061 NDVI (250 m, 16-day) | cropping intensity, cropland check | NASA LP DAAC, accessed via ORNL DAAC MODIS Web Service |
| ERA5-Land (via Open-Meteo) | independent cross-check of POWER | Copernicus Climate Change Service |
| SPAM 2020 | crops actually grown at each site (validation) | IFPRI, MapSPAM |
| SoilGrids 2.0 | soil texture, organic carbon, pH | ISRIC — World Soil Information |
| FAO ECOCROP and FAO-56 | crop climate ranges, Kc, ET0 | FAO |

## References

- Allen, R. G., Pereira, L. S., Raes, D., & Smith, M. (1998). *Crop evapotranspiration: Guidelines for computing crop water requirements* (FAO Irrigation and Drainage Paper No. 56). FAO.
- Didan, K. (2021). *MODIS/Terra Vegetation Indices 16-Day L3 Global 250m SIN Grid V061* [Data set]. NASA EOSDIS Land Processes DAAC.
- Muñoz-Sabater, J., et al. (2021). ERA5-Land: A state-of-the-art global reanalysis dataset for land applications. *Earth System Science Data, 13*(9), 4349–4383.
- Poggio, L., de Sousa, L. M., Batjes, N. H., et al. (2021). SoilGrids 2.0: Producing soil information for the globe with quantified spatial uncertainty. *SOIL, 7*(1), 217–240.
- Sparks, A. H. (2018). nasapower: A NASA POWER global meteorology, surface solar energy and climatology data client for R. *Journal of Open Source Software, 3*(30), 1035.

## How to cite

If you use CropShift, please cite the software via `CITATION.cff` (the GitHub "Cite this repository" button). A paper describing the study is in preparation.

## Responsible use

- CropShift is a decision-support tool, not a replacement for local agronomic advice. Rotation scores are model estimates. They do not account for markets, inputs or local policy.
- The AI agronomist only explains numbers computed by the backend, and a verifier blocks explanations that do not match them. Even so, it can still make mistakes, especially in lower-resource languages.
- **AI-assistance disclosure:** parts of the code, documentation and demo media were produced with the help of AI tools, then reviewed and tested by the authors.
- No NASA logos or branding are used. NASA data are used under NASA's open data policy.

## Acknowledgements

CropShift was first developed during the NASA Space Apps Challenge 2026. We thank the providers of NASA POWER, MODIS (LP DAAC / ORNL DAAC), ERA5-Land (Copernicus), SPAM (IFPRI), FAO and ISRIC SoilGrids for open data.

## License

MIT — see [LICENSE](LICENSE).

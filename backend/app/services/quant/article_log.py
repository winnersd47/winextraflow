"""Article Evolution Log — tracks MQL5 articles processed by the evolutionary protocol.

Each article is classified, components extracted, and architecture evolved.
This log provides traceability: which article contributed what to the system.

The class called itself persistent long before it was. Everything below the
built-in history lived in one Python list and died with the process, so
auto_evolution could fetch MQL5, classify five articles, log "evolved" — and
leave nothing behind. Scheduling that produces a job that runs forever and
accumulates nothing, and `is_processed` never recognises an article, so the
same five are re-processed on every run.

So articles learned at runtime are now mirrored into a JSON file beside the
database. The built-in history stays in code and is NOT written to the file:
it is the baseline, the file is only what has been learned since, and keeping
them apart means editing the baseline can never conflict with the store.

Saving never raises. A dashboard that cannot write its audit trail should
still serve the dashboard.
"""

import json
import logging
import os
import tempfile
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path

logger = logging.getLogger(__name__)

# backend/app/services/quant/article_log.py -> backend/article_evolution.json
STORE_PATH = Path(__file__).resolve().parents[3] / "article_evolution.json"


@dataclass
class ProcessedArticle:
    """Record of an article processed through the evolutionary protocol."""
    article_id: int             # MQL5 article number (e.g. 22211)
    url: str                    # Full URL
    title: str                  # Article title
    main_strategy_id: int       # Primary Strategy ID (1-7)
    secondary_ids: list[int]    # Secondary Strategy IDs
    components_extracted: list[str]  # New/strengthened components
    branch_impact: str          # Which branches affected
    evolution_summary: str      # What changed in architecture
    processed_at: str           # ISO timestamp


class ArticleEvolutionLog:
    """Persistent log of all articles processed by the evolutionary protocol."""

    def __init__(self, store_path: Path | None = None):
        self.store_path = Path(store_path) if store_path else STORE_PATH
        self.articles: list[ProcessedArticle] = []
        self._init_history()
        # Everything the built-in history declares is the baseline; the store
        # holds only what was learned afterwards.
        self._builtin_ids = {a.article_id for a in self.articles}
        self._load()

    def _load(self) -> None:
        """Merge the learned-article store into the built-in history."""
        if not self.store_path.exists():
            return
        try:
            raw = json.loads(self.store_path.read_text(encoding="utf-8"))
        except Exception as e:
            logger.warning(f"article store unreadable ({self.store_path}): {e}")
            return

        known = {a.article_id for a in self.articles}
        loaded = 0
        for item in raw.get("articles", []):
            try:
                aid = int(item["article_id"])
            except (KeyError, TypeError, ValueError):
                continue
            if aid in known:
                continue
            try:
                self.articles.append(ProcessedArticle(
                    article_id=aid,
                    url=str(item.get("url", "")),
                    title=str(item.get("title", "")),
                    main_strategy_id=int(item.get("main_strategy_id", 5)),
                    secondary_ids=[int(x) for x in item.get("secondary_ids", [])],
                    components_extracted=[str(x) for x in item.get("components_extracted", [])],
                    branch_impact=str(item.get("branch_impact", "")),
                    evolution_summary=str(item.get("evolution_summary", "")),
                    processed_at=str(item.get("processed_at", "")),
                ))
            except (TypeError, ValueError) as e:
                logger.warning(f"article {aid} in store is malformed, skipped: {e}")
                continue
            known.add(aid)
            loaded += 1
        if loaded:
            logger.info(f"article store: {loaded} learned articles loaded from {self.store_path}")

    def _save(self) -> None:
        """Write the learned articles out, atomically. Never raises."""
        learned = [a for a in self.articles if a.article_id not in self._builtin_ids]
        payload = {
            "note": "Articles learned at runtime. The built-in history lives in "
                    "article_log.py and is deliberately not duplicated here.",
            "saved_at": datetime.now(timezone.utc).isoformat(),
            "articles": [a.__dict__ for a in learned],
        }
        try:
            self.store_path.parent.mkdir(parents=True, exist_ok=True)
            # Temp file in the same directory, then replace: a crash mid-write
            # leaves the previous store intact rather than a truncated one.
            fd, tmp = tempfile.mkstemp(dir=self.store_path.parent, suffix=".tmp")
            try:
                with os.fdopen(fd, "w", encoding="utf-8") as fh:
                    json.dump(payload, fh, ensure_ascii=False, indent=2)
                os.replace(tmp, self.store_path)
            except BaseException:
                Path(tmp).unlink(missing_ok=True)
                raise
        except Exception as e:
            logger.warning(f"article store not written ({self.store_path}): {e}")

    def _init_history(self):
        """Pre-load articles that were processed before this log existed."""
        self.articles = [
            ProcessedArticle(
                article_id=19738,
                url="https://www.mql5.com/ru/articles/19738",
                title="Вероятностный анализ свечных паттернов и пробоев",
                main_strategy_id=4,
                secondary_ids=[2, 6, 7],
                components_extracted=["pattern_probability", "volume_confirmation", "instrument_dna", "breakout_confirmation"],
                branch_impact="Breakout(4) strengthened, Mean Reversion(2) + Statistical(6) enriched",
                evolution_summary="Added 4 emerging components: pattern probability engine, volume confirmation, instrument DNA profiler, breakout confirmation logic. Components: 17→21.",
                processed_at="2026-05-13T12:00:00Z",
            ),
            ProcessedArticle(
                article_id=22211,
                url="https://www.mql5.com/ru/articles/22211",
                title="Сеточный советник на клеточном автомате с онлайн-обучением",
                main_strategy_id=7,
                secondary_ids=[1, 2, 3, 5],
                components_extracted=["cellular_automaton", "online_learning", "strategy_archetypes", "network_health", "genome_mutation", "consensus_dynamics", "population_logic"],
                branch_impact="ML/AI(7) BREAKTHROUGH: population logic activated. Trend(1), MeanRev(2), Range(3), MultiInd(5) enriched via archetypes.",
                evolution_summary="BREAKTHROUGH article. 6 new + 1 upgraded components. Cellular automaton with 10K agents, online learning without interruption, genome mutation, strategy archetype system. Population logic promoted: planned→emerging. Architecture: 21→27 components.",
                processed_at="2026-05-13T13:00:00Z",
            ),
            # ─── Batch: 13 articles processed 2026-05-13 ─────
            ProcessedArticle(
                article_id=22474,
                url="https://www.mql5.com/ru/articles/22474",
                title="ML-пайплайн в MQL5: от матриц до ONNX",
                main_strategy_id=7,
                secondary_ids=[1, 5],
                components_extracted=["onnx_inference", "feature_pipeline", "pca_compression"],
                branch_impact="ML/AI(7) ACCELERATING: production ML pipeline. LSTM+PCA+ONNX.",
                evolution_summary="ML inference pipeline: Python trains LSTM→ONNX, MQL5 runs PCA+StandardScaler+inference in-terminal. Separation of training/inference as architectural pattern.",
                processed_at="2026-05-13T14:00:00Z",
            ),
            ProcessedArticle(
                article_id=22562,
                url="https://www.mql5.com/ru/articles/22562",
                title="GDformer: внимание, память и рыночные паттерны",
                main_strategy_id=7,
                secondary_ids=[1, 2],
                components_extracted=["learnable_memory", "cross_attention_dictionary", "pattern_abstention", "sparse_attention"],
                branch_impact="ML/AI(7) BREAKTHROUGH: learnable market memory + abstention logic (refuse trade when no pattern).",
                evolution_summary="GDformer architecture: dictionary-based cross-attention O(TN) replaces O(T²). Learnable memory matches regimes. Sparse attention preserves absolute scores. 'No pattern' detection = risk-aware abstention.",
                processed_at="2026-05-13T14:01:00Z",
            ),
            ProcessedArticle(
                article_id=19697,
                url="https://www.mql5.com/ru/articles/19697",
                title="Интерактивное тестирование с статистическими уровнями",
                main_strategy_id=3,
                secondary_ids=[2, 5],
                components_extracted=["statistical_levels", "kde_mode_estimation", "zscore_signals"],
                branch_impact="Range(3) EVOLVING: statistical distribution layers for S/R detection.",
                evolution_summary="Z-score signal engine + KDE modal estimation + percentile-based support/resistance. Statistical approach to range detection.",
                processed_at="2026-05-13T14:02:00Z",
            ),
            ProcessedArticle(
                article_id=19931,
                url="https://www.mql5.com/ru/articles/19931",
                title="Архимедовы копулы в MQL5 для парного трейдинга",
                main_strategy_id=6,
                secondary_ids=[2, 7],
                components_extracted=["copula_dependency", "tail_dependency_model", "conditional_probability_signals"],
                branch_impact="Statistical(6) ACCELERATING: copula-based dependency modeling. Clayton/Gumbel/Frank tail analysis.",
                evolution_summary="6 Archimedean copula families for asymmetric tail dependency. Conditional probability triggers (0.05/0.95). Pairs trading via joint distribution analysis.",
                processed_at="2026-05-13T14:03:00Z",
            ),
            ProcessedArticle(
                article_id=20020,
                url="https://www.mql5.com/ru/articles/20020",
                title="Кодекс рыночных состояний: побитовое обучение",
                main_strategy_id=5,
                secondary_ids=[1, 7],
                components_extracted=["bitwise_pattern_encoding", "pattern_combination_synergy", "oscillator_decomposition"],
                branch_impact="MultiInd(5) EVOLVING: pattern synergy detection via bitwise combination of RSI+DeMarker signals.",
                evolution_summary="5 signal patterns from RSI+DeMarker decomposition. Bitwise encoding enables systematic combination testing. Forward-tested: avoids mutual pattern cancellation.",
                processed_at="2026-05-13T14:04:00Z",
            ),
            ProcessedArticle(
                article_id=19850,
                url="https://www.mql5.com/ru/articles/19850",
                title="ML-пайплайн: одновременность меток (label concurrency)",
                main_strategy_id=7,
                secondary_ids=[6],
                components_extracted=["label_uniqueness_weighting", "purged_kfold", "sequential_bootstrap", "temporal_overlap_correction"],
                branch_impact="ML/AI(7) CORE EVOLUTION: fundamental ML training improvement. Fixes IID violation in financial data.",
                evolution_summary="Triple-barrier label concurrency fix: uniqueness weighting, purged K-Fold CV, sequential bootstrap. Prevents overfitting from overlapping observation windows. Applies to ALL ML strategies.",
                processed_at="2026-05-13T14:05:00Z",
            ),
            ProcessedArticle(
                article_id=19589,
                url="https://www.mql5.com/ru/articles/19589",
                title="Статистический анализ ценовых уровней",
                main_strategy_id=3,
                secondary_ids=[2],
                components_extracted=["statistical_levels", "distribution_shape_analysis"],
                branch_impact="Range(3) GROWING: skewness+kurtosis as regime indicators.",
                evolution_summary="Statistical level generation via mean/median/mode/stddev/percentiles. Distribution shape (skewness, kurtosis) as market state features. ATR-scaled dynamic thresholds.",
                processed_at="2026-05-13T14:06:00Z",
            ),
            ProcessedArticle(
                article_id=18361,
                url="https://www.mql5.com/ru/articles/18361",
                title="Гауссова копула и t-копула Стьюдента",
                main_strategy_id=6,
                secondary_ids=[7],
                components_extracted=["gaussian_copula", "student_t_copula", "tail_dependency_coefficients", "ecdf_marginals"],
                branch_impact="Statistical(6) ACCELERATING: elliptic copulas for tail risk quantification.",
                evolution_summary="Gaussian + Student-t copula implementations. ECDF for non-parametric marginals. Tail dependency coefficients quantify joint extreme events. Foundation for portfolio crash hedging.",
                processed_at="2026-05-13T14:07:00Z",
            ),
            ProcessedArticle(
                article_id=19077,
                url="https://www.mql5.com/ru/articles/19077",
                title="Торговля по линиям тренда (наименьшие квадраты)",
                main_strategy_id=1,
                secondary_ids=[3, 5],
                components_extracted=["least_squares_trendline", "swing_detection", "dynamic_sr_generation"],
                branch_impact="Trend(1) EVOLVING: algorithmic trendline construction replaces manual drawing.",
                evolution_summary="Least-squares regression for dynamic S/R lines from swing points. Angle constraints + penetration tolerance. Auto-execution on touch confirmation.",
                processed_at="2026-05-13T14:08:00Z",
            ),
            ProcessedArticle(
                article_id=18971,
                url="https://www.mql5.com/ru/articles/18971",
                title="Тестер стратегий для Python и MetaTrader 5",
                main_strategy_id=5,
                secondary_ids=[7],
                components_extracted=["python_trade_simulator", "margin_mode_engine", "sqlite_trade_history"],
                branch_impact="MultiInd(5) GROWING: Python backtesting infrastructure.",
                evolution_summary="Python TradeSimulator mirroring MT5 tester. Multi-margin-mode support (Forex/CFD/Futures). SQLite deal history. Foundation for Python-based strategy evolution.",
                processed_at="2026-05-13T14:09:00Z",
            ),
            ProcessedArticle(
                article_id=19460,
                url="https://www.mql5.com/ru/articles/19460",
                title="ДНК-профиль рынка",
                main_strategy_id=2,
                secondary_ids=[1, 3, 7],
                components_extracted=["market_dna_profiling", "cosine_distance_regime_shift", "fractal_cycle_analysis", "session_decomposition"],
                branch_impact="MeanRev(2) EVOLVING + instrument_dna STRENGTHENED. 17-metric genetic fingerprint per ticker.",
                evolution_summary="17-metric quantitative fingerprint: wick ratios, volatility clustering, fractal cycles, retracement distribution, session ranges. Cosine/L2 distance for mutation (regime shift) detection. Diagnostic layer, not signal generator.",
                processed_at="2026-05-13T14:10:00Z",
            ),
            ProcessedArticle(
                article_id=21507,
                url="https://www.mql5.com/ru/articles/21507",
                title="Статистический арбитраж: коинтеграция + DuckDB",
                main_strategy_id=6,
                secondary_ids=[2, 7],
                components_extracted=["cointegration_engine", "eigenvector_stability", "olap_analytics", "structural_break_detection"],
                branch_impact="Statistical(6) BREAKTHROUGH: full cointegration pipeline with real-time stability monitoring.",
                evolution_summary="Engle-Granger + Johansen cointegration. Rolling eigenvector comparison for weight stability. DuckDB OLAP 23x faster than SQLite. CUSUM + Chow structural break detection. Multi-asset basket arbitrage.",
                processed_at="2026-05-13T14:11:00Z",
            ),
            ProcessedArticle(
                article_id=19365,
                url="https://www.mql5.com/ru/articles/19365",
                title="Автоматизация BOS и ChOCh (структурные пробои)",
                main_strategy_id=4,
                secondary_ids=[1, 3],
                components_extracted=["structure_break_detector", "change_of_character", "fractal_pivot_engine", "closed_bar_confirmation"],
                branch_impact="Breakout(4) ACCELERATING: BOS+ChOCh as early/confirmed structure shift detection.",
                evolution_summary="Fractal-based pivot detection → ChOCh (early warning: failed higher high) + BOS (confirmation: decisive close beyond swing). Closed-bar-only logic prevents repainting. Pruning of aged fractals.",
                processed_at="2026-05-13T14:12:00Z",
            ),
            # ─── Batch 2: 12 articles processed 2026-05-14 ───
            ProcessedArticle(
                article_id=20327,
                url="https://www.mql5.com/ru/articles/20327",
                title="AVPT: профиль объёма, ликвидность и рыночная память",
                main_strategy_id=2,
                secondary_ids=[3, 4, 6],
                components_extracted=["volume_profile_engine", "market_memory_layer", "hvn_lvn_detection", "poc_value_area"],
                branch_impact="MeanRev(2) ACCELERATING + Range(3) enriched. Volume profile as institutional memory.",
                evolution_summary="Volume Profile with 200-bin distribution: POC, VAH/VAL, HVN/LVN nodes. 'Market memory' concept — past institutional volume as predictive framework. LVN penetration = breakout confirmation.",
                processed_at="2026-05-14T10:00:00Z",
            ),
            ProcessedArticle(
                article_id=20271,
                url="https://www.mql5.com/ru/articles/20271",
                title="Рыночное позиционирование по VGT: тау Кендалла + дистанционная корреляция",
                main_strategy_id=6,
                secondary_ids=[5, 7],
                components_extracted=["kendall_tau_independence", "bayesian_ucb_optimizer", "indicator_pair_selection", "distance_correlation"],
                branch_impact="Statistical(6) CORE EVOLUTION: Bayesian multi-armed bandit for indicator selection.",
                evolution_summary="Kendall tau + distance correlation for indicator independence. Bayesian UCB optimization across 100 pattern combinations. F1-score as reward. Best pair: ADX+MFI (independence=0.968).",
                processed_at="2026-05-14T10:01:00Z",
            ),
            ProcessedArticle(
                article_id=20287,
                url="https://www.mql5.com/ru/articles/20287",
                title="Автоматизация греков Блэка-Шоулза: гамма-скальпинг",
                main_strategy_id=6,
                secondary_ids=[2, 3],
                components_extracted=["delta_hedge_engine", "gamma_scalping", "options_greeks_realtime", "time_decay_awareness"],
                branch_impact="Statistical(6) ACCELERATING: options math (delta-neutral + gamma scalping).",
                evolution_summary="Real-time Black-Scholes Greeks computation. Delta-neutral hedging with adaptive frequency based on Gamma. Time-decay logic near expiration. Multi-layer risk controls.",
                processed_at="2026-05-14T10:02:00Z",
            ),
            ProcessedArticle(
                article_id=19290,
                url="https://www.mql5.com/ru/articles/19290",
                title="VWAP тиковый буфер + дисбаланс на коротком окне",
                main_strategy_id=5,
                secondary_ids=[6, 4],
                components_extracted=["tick_vwap_engine", "order_flow_reconstruction", "microstructure_analysis", "spread_filter"],
                branch_impact="MultiInd(5) EVOLVING: microstructure signals from tick data without order book.",
                evolution_summary="Circular tick buffer VWAP. Order flow reconstruction from ticks (no order book needed). Cheap-spread filter: spread < ATR*0.3-0.7. Hysteresis prevents whipsaw.",
                processed_at="2026-05-14T10:03:00Z",
            ),
            ProcessedArticle(
                article_id=20309,
                url="https://www.mql5.com/ru/articles/20309",
                title="Стратегия на Индексе цветочной волатильности (FVI)",
                main_strategy_id=1,
                secondary_ids=[5],
                components_extracted=["grandi_rose_oscillator", "volatility_adaptive_indicator", "math_geometry_trading"],
                branch_impact="Trend(1) GROWING: mathematical geometry as adaptive volatility oscillator.",
                evolution_summary="Grandi's Rose curves adapted as trading indicator. ATR-normalized q=k(Close-MA)/ATR drives polar coordinates. Bounded [-1,+1] oscillator with asymmetric frequency control.",
                processed_at="2026-05-14T10:04:00Z",
            ),
            ProcessedArticle(
                article_id=20451,
                url="https://www.mql5.com/ru/articles/20451",
                title="ML архитектура: от экспериментов к воспроизводимости",
                main_strategy_id=7,
                secondary_ids=[2, 5],
                components_extracted=["dual_layer_caching", "meta_label_features", "onnx_byte_validation", "numba_jit_acceleration"],
                branch_impact="ML/AI(7) CORE EVOLUTION: reproducible ML pipeline with meta-labeling.",
                evolution_summary="Production ML pipeline: tick RAM cache + Parquet bars. Meta-label features (rolling accuracy/F1). ONNX byte-level validation Python↔MQL5. Numba JIT for rolling metrics. Purged K-Fold + triple-barrier.",
                processed_at="2026-05-14T10:05:00Z",
            ),
            ProcessedArticle(
                article_id=22377,
                url="https://www.mql5.com/ru/articles/22377",
                title="MLP на признаках марковской цепи в MQL5",
                main_strategy_id=7,
                secondary_ids=[1, 2],
                components_extracted=["markov_chain_features", "state_transition_matrix", "entropy_filtering", "probabilistic_regime_encoding"],
                branch_impact="ML/AI(7) EVOLVING: Markov chain as feature preprocessor for neural nets.",
                evolution_summary="3-state Markov chain (down/flat/up) → transition matrix → 15 features (N-step forecast, lagged states, Shannon entropy) → MLP(15→24→2). Entropy threshold filters uncertain predictions. 57% accuracy vs 51% raw baseline.",
                processed_at="2026-05-14T10:06:00Z",
            ),
            ProcessedArticle(
                article_id=22403,
                url="https://www.mql5.com/ru/articles/22403",
                title="Байесовский вывод: дискретный и непрерывный",
                main_strategy_id=7,
                secondary_ids=[2, 6],
                components_extracted=["bayesian_sequential_update", "adaptive_forgetting_factor", "change_point_detection", "posterior_predictive"],
                branch_impact="ML/AI(7) ACCELERATING: Bayesian regime detection with adaptive forgetting.",
                evolution_summary="Beta-Binomial conjugate Bayesian update. Adaptive forgetting (gamma decay) for non-stationary markets. Change-point detection: ~17-20 obs to detect regime shift vs infinite lag in classical. LogSumExp numerical stability.",
                processed_at="2026-05-14T10:07:00Z",
            ),
            ProcessedArticle(
                article_id=17518,
                url="https://www.mql5.com/ru/articles/17518",
                title="Бимодальный Market Profile с дельтой и памятью",
                main_strategy_id=3,
                secondary_ids=[2, 6],
                components_extracted=["bimodal_profile_detection", "delta_profile_aggressor", "composite_session_memory", "absorption_detection"],
                branch_impact="Range(3) ACCELERATING: multi-cluster session detection + aggressor flow analysis.",
                evolution_summary="Bimodal Value Area with secondary POC detection (55% threshold). Delta Profile: net buy/sell aggressor volume per level. Composite memory: 20-session exponential decay. Absorption detection when POC delta > 40% of activity.",
                processed_at="2026-05-14T10:08:00Z",
            ),
            ProcessedArticle(
                article_id=20065,
                url="https://www.mql5.com/ru/articles/20065",
                title="Стратегия на псевдокорреляции Пирсона",
                main_strategy_id=5,
                secondary_ids=[1, 2],
                components_extracted=["pseudo_pearson_correlation", "multi_oscillator_fusion", "divergence_exploitation"],
                branch_impact="MultiInd(5) GROWING: 3-oscillator fusion into single metric [-1,+1].",
                evolution_summary="Modified Pearson with third variable: combines DEM+MFI relative to RSI baseline. Convergence strategy (+0.5 threshold) + divergence exploitation (-0.5). Reduces 3 indicators to 1 metric.",
                processed_at="2026-05-14T10:09:00Z",
            ),
            ProcessedArticle(
                article_id=22242,
                url="https://www.mql5.com/ru/articles/22242",
                title="От CPU к GPU: OpenCL для паттернов и Monte Carlo",
                main_strategy_id=7,
                secondary_ids=[4, 5],
                components_extracted=["gpu_pattern_matching", "monte_carlo_trade_simulation", "opencl_parallel_compute", "statistical_similarity_engine"],
                branch_impact="ML/AI(7) EVOLVING: GPU-accelerated pattern recognition + Monte Carlo outcome simulation.",
                evolution_summary="OpenCL GPU kernel for candlestick similarity matching against history. Two-phase: parallel pattern match → local aggregation. Monte Carlo trade simulation with worst-case SL-first modeling. Statistical backtesting of visual similarity.",
                processed_at="2026-05-14T10:10:00Z",
            ),
            ProcessedArticle(
                article_id=22390,
                url="https://www.mql5.com/ru/articles/22390",
                title="Bull Optimization Algorithm (BOA)",
                main_strategy_id=7,
                secondary_ids=[5],
                components_extracted=["multiplicative_mutation", "chaotic_reset_mutation", "inertia_decay_exploration", "population_metaheuristic"],
                branch_impact="ML/AI(7) GROWING: new metaheuristic for parameter optimization. Multiplicative mutation auto-scales to gene magnitude.",
                evolution_summary="Population-based optimizer: no selection operator, two-point crossover with global best, multiplicative mutation (v±omega*r*v). Chaotic mutation (0.1%) escapes local minima. Linear inertia decay 0.1→0.0001. Best at 5-25 dimensions.",
                processed_at="2026-05-14T10:11:00Z",
            ),
            # ─── Batch 3: 12 articles processed 2026-05-14 ───
            ProcessedArticle(
                article_id=22502,
                url="https://www.mql5.com/ru/articles/22502",
                title="ReGEN-TAD: многоконтурная оценка риска (Окончание)",
                main_strategy_id=7,
                secondary_ids=[2],
                components_extracted=["multi_circuit_risk", "cascading_error_propagation", "delayed_feedback_learning", "generative_verification"],
                branch_impact="ML/AI(7) BREAKTHROUGH: multi-contour risk assessment with cascading error correction.",
                evolution_summary="Three parallel outputs: primary forecast, refined forecast (with error structure), input reconstruction. Representational inconsistency = risk signal. Delayed-feedback learning adjusts prior predictions before new data. +27.5% return on EURUSD H1.",
                processed_at="2026-05-14T11:00:00Z",
            ),
            ProcessedArticle(
                article_id=22432,
                url="https://www.mql5.com/ru/articles/22432",
                title="ReGEN-TAD: оценка риска по несогласованности представлений",
                main_strategy_id=7,
                secondary_ids=[1, 2],
                components_extracted=["risk_tokenization", "dual_path_analysis", "transformer_lstm_ensemble", "confidence_divergence_detector"],
                branch_impact="ML/AI(7) CORE EVOLUTION: risk as latent representation divergence between Transformer and LSTM paths.",
                evolution_summary="Dual-path: Transformer (global) + LSTM (sequential) independently analyze market. Disagreement → risk token embedded in decision space. Detects 'moments when confidence rips' without external volatility filters. OpenCL GPU acceleration.",
                processed_at="2026-05-14T11:01:00Z",
            ),
            ProcessedArticle(
                article_id=22396,
                url="https://www.mql5.com/ru/articles/22396",
                title="ReGEN-TAD: фреймворк генеративной оценки аномалий",
                main_strategy_id=7,
                secondary_ids=[6],
                components_extracted=["anomaly_ensemble_score", "latent_density_estimator", "residual_dynamics_tracker", "distributional_shift_detector"],
                branch_impact="ML/AI(7) ACCELERATING: 6-metric anomaly scoring (reconstruction, forecast, density, residuals, distribution, attribution).",
                evolution_summary="Dual-encoder Transformer+LSTM → unified latent space. 6 diagnostic metrics for anomaly detection. Unsupervised training with iterative data cleaning. Interpretable factor attribution identifies which features drive anomalies.",
                processed_at="2026-05-14T11:02:00Z",
            ),
            ProcessedArticle(
                article_id=22230,
                url="https://www.mql5.com/ru/articles/22230",
                title="Метапромптинг торговых сигналов в MQL5 (Claude API)",
                main_strategy_id=7,
                secondary_ids=[1, 5],
                components_extracted=["llm_signal_generator", "meta_prompt_optimizer", "self_improving_instructions", "natural_language_gradient"],
                branch_impact="ML/AI(7) BREAKTHROUGH: LLM-based self-improving signal generation. Gradient descent in natural language space.",
                evolution_summary="Three-tier: Signal LLM → Evaluator (accuracy+PF) → Meta-LLM rewrites prompt from failures. 'Gradient descent in prompt space.' Claude API. 85.86% win rate, 1.35 PF, 2.77 Sharpe on EURUSD M15. Daily reoptimization if accuracy < 52%.",
                processed_at="2026-05-14T11:03:00Z",
            ),
            ProcessedArticle(
                article_id=19911,
                url="https://www.mql5.com/ru/articles/19911",
                title="Интеллектуальный торговый менеджер (AutoProtect)",
                main_strategy_id=5,
                secondary_ids=[1],
                components_extracted=["breakeven_engine", "trailing_stop_module", "partial_close_logic", "position_lifecycle_manager"],
                branch_impact="MultiInd(5) GROWING: modular position management (BE + trail + partial close).",
                evolution_summary="Three-module trade manager: break-even trigger, incremental trailing stop, percentage-based partial close. Magic-number filtering for multi-EA environments. Freeze-level compliance checks.",
                processed_at="2026-05-14T11:04:00Z",
            ),
            ProcessedArticle(
                article_id=19576,
                url="https://www.mql5.com/ru/articles/19576",
                title="UT BOT: преодоление паралича исполнения",
                main_strategy_id=1,
                secondary_ids=[4, 5],
                components_extracted=["atr_dynamic_trailing", "execution_paralysis_solution", "session_volatility_filter", "iterative_lot_sizing"],
                branch_impact="Trend(1) EVOLVING: ATR-dynamic trailing with execution discipline system.",
                evolution_summary="ATR-based dynamic trailing: nLoss = a*ATR. Single-period EMA for lag-free signals. Risk-based lot sizing with iterative margin check. Daily/overall drawdown limits. London-NY session filter.",
                processed_at="2026-05-14T11:05:00Z",
            ),
            ProcessedArticle(
                article_id=19137,
                url="https://www.mql5.com/ru/articles/19137",
                title="Индикатор смещения настроений (Sentiment Tilt Meter)",
                main_strategy_id=5,
                secondary_ids=[1, 2],
                components_extracted=["sentiment_oscillator", "multi_timeframe_fusion", "multi_criteria_signal_acceptance", "candle_micro_features"],
                branch_impact="MultiInd(5) EVOLVING: sentiment as 3-feature candle analysis fused across timeframes.",
                evolution_summary="Per-candle: body ratio + close position + volatility-adjusted distance → bar score. Multi-timeframe weighted fusion. Exponential smoothing → [-100,+100] sentiment index. Triple-criteria acceptance: magnitude + sign-hold + momentum.",
                processed_at="2026-05-14T11:06:00Z",
            ),
            ProcessedArticle(
                article_id=22383,
                url="https://www.mql5.com/ru/articles/22383",
                title="Событийная архитектура в MQL5",
                main_strategy_id=5,
                secondary_ids=[7],
                components_extracted=["event_driven_architecture", "internal_message_bus", "decoupled_analysis_execution", "selective_signal_aggregation"],
                branch_impact="MultiInd(5) CORE EVOLUTION: event-driven decoupling of analysis from execution. +143% return, 3.9 PF.",
                evolution_summary="Indicators as event generators → custom events via OnChartEvent → internal message bus → selective aggregation → execution. Decouples analysis from trading. 18 trades / 3 years, 50% WR, 4:1 P/L ratio, +143%, PF 3.9.",
                processed_at="2026-05-14T11:07:00Z",
            ),
            ProcessedArticle(
                article_id=22196,
                url="https://www.mql5.com/ru/articles/22196",
                title="Экономический календарь MQL5: новостной фильтр",
                main_strategy_id=5,
                secondary_ids=[1, 4],
                components_extracted=["economic_calendar_filter", "news_volatility_shield", "dual_mode_testing", "event_importance_ranking"],
                branch_impact="MultiInd(5) GROWING: news as volatility filter (reduce size pre-NFP/CPI/GDP).",
                evolution_summary="CalendarValueHistory + CalendarValueLast for economic events. Multi-level filter: currency → importance → code → time window. Position sizing reduction during high-impact windows. One code, two modes (live + backtest).",
                processed_at="2026-05-14T11:08:00Z",
            ),
            ProcessedArticle(
                article_id=20054,
                url="https://www.mql5.com/ru/articles/20054",
                title="Греки опционов: Гамма и Дельта (основы)",
                main_strategy_id=6,
                secondary_ids=[2],
                components_extracted=["options_greeks_foundation", "gamma_risk_categorization", "dynamic_expiry_calculation"],
                branch_impact="Statistical(6) GROWING: options Greeks foundation with risk categorization.",
                evolution_summary="Black-Scholes Delta+Gamma computation for EU50. High/moderate/low risk categorization via thresholds. Dynamic time-to-expiry. CSV export for historical analysis. Foundation for gamma scalping (#20287).",
                processed_at="2026-05-14T11:09:00Z",
            ),
            ProcessedArticle(
                article_id=18132,
                url="https://www.mql5.com/ru/articles/18132",
                title="Color Harmony Algorithm (CHA): метаэвристика",
                main_strategy_id=7,
                secondary_ids=[5],
                components_extracted=["color_harmony_optimizer", "diversity_maintenance_geometry", "adaptive_noise_scaling", "concentration_dispersion_phases"],
                branch_impact="ML/AI(7) GROWING: new metaheuristic with explicit diversity control via circle geometry.",
                evolution_summary="50 agents on 100-sector hue circle, 10 groups with leaders. Concentration: offspring from harmonic parent pairs. Dispersion: replaces solutions near center when diversity drops. Adaptive Gaussian noise 10%→1%. Best for compact parameter calibration.",
                processed_at="2026-05-14T11:10:00Z",
            ),
            ProcessedArticle(
                article_id=18937,
                url="https://www.mql5.com/ru/articles/18937",
                title="Синхронизация графиков для мультитаймфрейм-анализа",
                main_strategy_id=5,
                secondary_ids=[1, 3],
                components_extracted=["multi_chart_sync", "timeframe_hierarchy_propagation", "object_clone_system"],
                branch_impact="MultiInd(5) GROWING: multi-timeframe object synchronization as analysis infrastructure.",
                evolution_summary="Event-driven object sync across H1→M30→M15→M5. Clone-and-propagate with unique IDs. Supports trendlines, Fibonacci, rectangles. Infrastructure component for multi-timeframe analysis.",
                processed_at="2026-05-14T11:11:00Z",
            ),
            # ─── Telegram channel: "Трейдинг: Индикаторы и Стратегии" (347 messages) ───
            ProcessedArticle(
                article_id=90001,
                url="https://t.me/trading_strategy_and_indicators",
                title="Telegram: Трейдинг: Индикаторы и Стратегии (347 сообщений)",
                main_strategy_id=5,
                secondary_ids=[1, 2, 3, 4, 6, 7],
                components_extracted=[
                    "rsi_oscillator", "macd_histogram", "bollinger_bands", "stochastic_oscillator",
                    "moving_average_crossover", "support_resistance_levels", "divergence_detection",
                    "candlestick_pattern_library", "trend_identification_rules", "risk_management_rules",
                    "take_profit_logic", "volume_analysis_basics", "news_trading_filter",
                    "zigzag_indicator", "adx_trend_strength", "fibonacci_retracement",
                    "psychological_discipline", "position_sizing_rules", "multi_timeframe_analysis",
                    "backtest_importance",
                ],
                branch_impact="ALL 7 branches enriched. Multi-Indicator(5) dominant with 313/347 messages. Educational foundation for all strategy types.",
                evolution_summary="347-message educational corpus from Telegram channel. 20 unique components extracted covering: oscillators (RSI, Stochastic, MACD), trend tools (MA, ADX, trendlines), pattern recognition (candlestick, Fibonacci, ZigZag), risk management (stop-loss, position sizing, psychology), and market structure (S/R levels, volume, divergence). Strengthens educational foundation across all strategy branches.",
                processed_at="2026-05-15T12:00:00Z",
            ),
            # ─── TradingView Community Strategies (16 strategies) ───
            ProcessedArticle(
                article_id=90002,
                url="https://ru.tradingview.com/scripts/",
                title="TradingView Community: 16 стратегий (Regime, ICT, Kalman, SMC, Grid...)",
                main_strategy_id=5,
                secondary_ids=[1, 2, 3, 4, 7],
                components_extracted=[
                    "regime_execution_logic", "ict_session_breakout", "kalman_filter_trading",
                    "liquidity_zone_detection", "smc_order_blocks", "donchian_breakout_system",
                    "opening_range_strategy", "multi_vote_entry", "htf_bias_filter",
                    "grid_geometric_system", "marubozu_filter", "partial_take_profit",
                ],
                branch_impact="ALL branches enriched. Breakout(4) +4 strategies. ML/AI(7) +2 (Quant Synthesis, Gold AI). Trend(1) +3 (Kalman, Regime, SuperTrend).",
                evolution_summary="16 TradingView community strategies catalogued with webhook templates. 12 new components: regime execution, ICT breakout, Kalman filters, liquidity zones, SMC order blocks, Donchian system, opening range, multi-vote entry, HTF bias, geometric grid, Marubozu filter, partial TP. 10 strategies MOEX-compatible.",
                processed_at="2026-05-19T14:00:00Z",
            ),
            # ─── Telegram: "Душевный трейдинг" (4903 messages) ───
            ProcessedArticle(
                article_id=90003,
                url="https://t.me/dushevniy_trading",
                title="Telegram: Душевный трейдинг (4903 сообщений) — MOEX сигналы, фьючерсы, акции",
                main_strategy_id=6,
                secondary_ids=[1, 2, 3, 4, 5, 7],
                components_extracted=[
                    "futures_basis_trading", "options_strategies", "moex_sector_rotation",
                    "dividend_strategy", "oil_correlation", "gold_safe_haven",
                    "bond_yield_analysis", "stop_loss_techniques", "position_management",
                    "morning_analysis_routine", "intraday_levels", "swing_trading_moex",
                    "earnings_trading", "market_sentiment_analysis", "risk_per_trade_calc",
                    "breakeven_trailing_system", "gap_trading_strategy", "volume_confirmation_moex",
                    "news_reaction_trading",
                ],
                branch_impact="ALL 7 branches enriched. Statistical(6) dominant (925 msgs). MOEX-focused: stocks, oil, gold, bonds. Largest single source: 4903 messages.",
                evolution_summary="4903-message MOEX trading corpus from 'Душевный трейдинг'. 19 unique components covering futures basis, options, sector rotation, dividends, oil/gold correlation, bonds, stop-loss techniques, position management, morning analysis, intraday levels, swing trading, earnings, sentiment, risk-per-trade, breakeven/trailing, gap trading, volume confirmation, news reaction.",
                processed_at="2026-05-20T10:00:00Z",
            ),
            # ─── "Душевный трейдинг" update: +959 new messages ───
            ProcessedArticle(
                article_id=90004,
                url="https://t.me/dushevniy_trading",
                title="Душевный трейдинг: обновление +959 сообщений (AI, макро, ставки ЦБ)",
                main_strategy_id=5,
                secondary_ids=[1, 2, 3, 7],
                components_extracted=[
                    "ai_trading_integration", "central_bank_rate_analysis",
                    "sanctions_geopolitical_filter", "ipo_trading_strategy",
                    "portfolio_rebalancing", "long_short_bias_system",
                    "macro_fundamental_overlay", "ruble_currency_impact",
                ],
                branch_impact="ML/AI(7) enriched: 552 AI mentions, ChatGPT integration. MultiInd(5) dominant: 362 msgs. New: macro overlay (ЦБ ставки, санкции, геополитика, IPO).",
                evolution_summary="959 new messages. Key new themes: AI/ИИ in trading (552 mentions), central bank rates (150), portfolio management (159), sanctions/geopolitics (48), IPO strategies (17). 8 new components: AI trading integration, CB rate analysis, sanctions filter, IPO strategy, portfolio rebalancing, long/short bias, macro overlay, currency impact.",
                processed_at="2026-05-20T12:30:00Z",
            ),
            # ─── Batch 4: 15 MQL5 articles 2026-05-20 ───
            ProcessedArticle(
                article_id=22679, url="https://www.mql5.com/ru/articles/22679",
                title="GDformer: внимание, память и паттерны (Окончание) — 33% return, Sharpe 2.52",
                main_strategy_id=7, secondary_ids=[1, 2],
                components_extracted=["consistency_embedding", "multi_pathway_fusion", "confidence_risk_scaling"],
                branch_impact="ML/AI(7) BREAKTHROUGH: consistency embedding measures Transformer↔LSTM disagreement → risk scaling. 33% return, 5.69% DD.",
                evolution_summary="GDformer Part 2: consistency embedding compares Transformer+LSTM pathways. Internal disagreement → risk reduction. GPU OpenCL. 135 trades, PF 1.65, Sharpe 2.52.",
                processed_at="2026-05-20T14:00:00Z",
            ),
            ProcessedArticle(
                article_id=22391, url="https://www.mql5.com/ru/articles/22391",
                title="MT5: Renko/Range/Volume, синтетика и стресс-тесты",
                main_strategy_id=5, secondary_ids=[3, 4, 7],
                components_extracted=["renko_range_bars", "synthetic_instrument_generator", "stress_test_framework", "custom_symbol_backtesting"],
                branch_impact="MultiInd(5) CORE EVOLUTION: trader becomes data architect. Renko + Range + Volume bars + synthetic instruments + stress testing.",
                evolution_summary="Non-temporal bar construction (Renko, Range, Volume). Synthetic instruments: k1*A ± k2*B. Stress-testing via custom symbols: spread widening, margin escalation.",
                processed_at="2026-05-20T14:01:00Z",
            ),
            ProcessedArticle(
                article_id=19141, url="https://www.mql5.com/ru/articles/19141",
                title="Определение минимального уровня риска для реалистичных целей прибыли",
                main_strategy_id=5, secondary_ids=[1],
                components_extracted=["minimum_risk_calculator", "realistic_profit_targets"],
                branch_impact="MultiInd(5) GROWING: risk-adjusted profit targeting.",
                evolution_summary="Mathematical framework: minimum risk level calculation for realistic profit goals. Risk-return optimization.",
                processed_at="2026-05-20T14:02:00Z",
            ),
            ProcessedArticle(
                article_id=21679, url="https://www.mql5.com/ru/articles/21679",
                title="Низкочастотные квантовые стратегии: OLAP-хранилище данных",
                main_strategy_id=7, secondary_ids=[6],
                components_extracted=["olap_data_warehouse", "low_frequency_quant"],
                branch_impact="ML/AI(7) EVOLVING: OLAP analytical data warehouse for quant strategies.",
                evolution_summary="OLAP-oriented data warehouse for low-frequency quant strategies. Structured analytical storage for backtesting and research.",
                processed_at="2026-05-20T14:03:00Z",
            ),
            ProcessedArticle(
                article_id=19756, url="https://www.mql5.com/ru/articles/19756",
                title="Свечи поглощения и стратегии работы с ликвидностью",
                main_strategy_id=4, secondary_ids=[2, 5],
                components_extracted=["engulfing_pattern_engine", "liquidity_sweep_detection"],
                branch_impact="Breakout(4) EVOLVING: engulfing patterns + liquidity sweeps.",
                evolution_summary="Engulfing candle optimization for long-term trades. Liquidity sweep detection for entry timing.",
                processed_at="2026-05-20T14:04:00Z",
            ),
            ProcessedArticle(
                article_id=19930, url="https://www.mql5.com/ru/articles/19930",
                title="Смешанные модели копул в MQL5",
                main_strategy_id=6, secondary_ids=[7],
                components_extracted=["mixed_copula_models", "dependency_optimization"],
                branch_impact="Statistical(6) ACCELERATING: mixed copula models for complex dependency structures.",
                evolution_summary="Mixed copula models: combining Gaussian + Clayton + Frank for optimal dependency fit. Parameter optimization via MLE.",
                processed_at="2026-05-20T14:05:00Z",
            ),
            ProcessedArticle(
                article_id=22525, url="https://www.mql5.com/ru/articles/22525",
                title="Алгоритм андского кондора (ACA) — метаэвристика",
                main_strategy_id=7, secondary_ids=[5],
                components_extracted=["andean_condor_optimizer", "thermal_soaring_exploration"],
                branch_impact="ML/AI(7) GROWING: new bio-inspired metaheuristic for parameter optimization.",
                evolution_summary="Andean Condor Algorithm: thermal soaring for exploration, dive for exploitation. Population-based optimizer for trading strategy parameters.",
                processed_at="2026-05-20T14:06:00Z",
            ),
            ProcessedArticle(
                article_id=20958, url="https://www.mql5.com/ru/articles/20958",
                title="Python тестер: несколько символов и таймфреймов",
                main_strategy_id=5, secondary_ids=[7],
                components_extracted=["multi_symbol_backtester", "multi_timeframe_backtester"],
                branch_impact="MultiInd(5) GROWING: Python multi-symbol/multi-TF backtesting framework.",
                evolution_summary="Python backtester extension: simultaneous multi-symbol + multi-timeframe testing. Portfolio-level strategy validation.",
                processed_at="2026-05-20T14:07:00Z",
            ),
            ProcessedArticle(
                article_id=19105, url="https://www.mql5.com/ru/articles/19105",
                title="Гармонический паттерн 'Летучая мышь'",
                main_strategy_id=2, secondary_ids=[5],
                components_extracted=["harmonic_bat_pattern", "fibonacci_harmonic_detection"],
                branch_impact="MeanRev(2) EVOLVING: harmonic Bat pattern with Fibonacci ratios.",
                evolution_summary="Automated Bat harmonic pattern detection. XA/AB/BC/CD Fibonacci ratio validation. Mean-reversion entry at D completion.",
                processed_at="2026-05-20T14:08:00Z",
            ),
            ProcessedArticle(
                article_id=19130, url="https://www.mql5.com/ru/articles/19130",
                title="Пробой диапазона предыдущего дня",
                main_strategy_id=4, secondary_ids=[3],
                components_extracted=["previous_day_range_breakout", "daily_range_calculation"],
                branch_impact="Breakout(4) GROWING: classic previous day range breakout reimagined.",
                evolution_summary="Previous day High/Low range breakout strategy. Dynamic range calculation with volume confirmation. Classic approach with modern filters.",
                processed_at="2026-05-20T14:09:00Z",
            ),
            ProcessedArticle(
                article_id=22444, url="https://www.mql5.com/ru/articles/22444",
                title="WebSocket EA → TradeMux REST в MT5",
                main_strategy_id=7, secondary_ids=[5],
                components_extracted=["rest_api_bridge", "websocket_to_rest_conversion"],
                branch_impact="ML/AI(7) GROWING: REST API bridge replacing WebSocket for EA communication.",
                evolution_summary="Replace WebSocket EA with TradeMux REST API. Simplified external system integration. HTTP-based trade execution from Python/JS.",
                processed_at="2026-05-20T14:10:00Z",
            ),
            ProcessedArticle(
                article_id=19099, url="https://www.mql5.com/ru/articles/19099",
                title="Гармонический паттерн 'Краб'",
                main_strategy_id=2, secondary_ids=[5],
                components_extracted=["harmonic_crab_pattern"],
                branch_impact="MeanRev(2) GROWING: harmonic Crab pattern (extreme Fibonacci extension).",
                evolution_summary="Automated Crab harmonic: XA 1.618 extension. Extreme reversal zones. Most volatile harmonic pattern.",
                processed_at="2026-05-20T14:11:00Z",
            ),
            ProcessedArticle(
                article_id=22395, url="https://www.mql5.com/ru/articles/22395",
                title="MetaTrader 5: от отладки до защиты EX5",
                main_strategy_id=7, secondary_ids=[],
                components_extracted=["ea_protection_framework"],
                branch_impact="ML/AI(7) GROWING: EA intellectual property protection.",
                evolution_summary="Debugging, profiling, and EX5 binary protection in MetaEditor. IP protection for commercial EAs.",
                processed_at="2026-05-20T14:12:00Z",
            ),
            # ─── TradingView Ideas + Blog + Top Strategies 2026 ───
            ProcessedArticle(
                article_id=90005,
                url="https://www.tradingview.com/ideas/",
                title="TradingView: 15 Top Ideas + Wizards + Blog + Top Strategies 2026",
                main_strategy_id=5,
                secondary_ids=[1, 2, 4, 6, 7],
                components_extracted=[
                    "smc_order_blocks_2026", "fair_value_gap_detection", "vwap_institutional",
                    "monday_range_weekly_bias", "liquidity_sweep_timing", "panic_selloff_detection",
                    "descending_triangle_breakout", "symmetrical_triangle_compression",
                    "institutional_accumulation_zones", "ai_chart_copilot",
                    "paper_trading_to_portfolio", "analyst_consensus_tracking",
                    "geopolitical_pressure_filter", "early_entry_advantage",
                ],
                branch_impact="ALL branches enriched. Key 2026 trends: SMC (ID4), VWAP institutional (ID5), AI Copilot (ID7). TradingView Wizards: Zeiierman (SMC education), Rodnee (backtesting). 15 live trading ideas analyzed. Blog: AI features, paper trading analytics.",
                evolution_summary="TradingView ecosystem analysis: 15 top trading ideas (BTCUSDT, XAUUSD, EURUSD, USOIL), Wizards program (SMC, institutional concepts), Blog (AI Copilot, portfolio analytics). 14 new components: SMC order blocks 2026, FVG detection, VWAP institutional, Monday range bias, liquidity sweep timing, panic selloff detection, triangle patterns, institutional accumulation, AI chart copilot, paper-to-portfolio, analyst consensus, geopolitical filter, early entry advantage.",
                processed_at="2026-05-20T15:00:00Z",
            ),
            # ─── Telegram: "BestStocks | Инвест-идеи США" (3835 messages) ───
            ProcessedArticle(
                article_id=90006,
                url="https://t.me/beststocks_usa",
                title="Telegram: BestStocks | Инвест-идеи США (3835 сообщений) — US stocks прогнозы",
                main_strategy_id=1,
                secondary_ids=[2, 3, 5, 7],
                components_extracted=[
                    "us_stock_screening", "price_target_forecasting", "buy_hold_sell_scoring",
                    "sector_rotation_us", "dividend_stock_selection", "ai_stock_analysis",
                    "portfolio_construction_us", "analyst_recommendation_tracking",
                    "earnings_forecast_model", "market_cap_classification",
                ],
                branch_impact="Trend(1) dominant: 434 messages. ML/AI(7): 282 (AI stock analysis). 3148 BUY + 399 HOLD + 142 SELL recommendations. US market focused: Finance(515), Tech(452), Energy(156), Health(114), REIT(15).",
                evolution_summary="3835-message US stock investment corpus from 'BestStocks'. 10 new components: stock screening, price target forecasting, BUY/HOLD/SELL scoring, US sector rotation, dividend selection, AI stock analysis, portfolio construction, analyst tracking, earnings forecast, market cap classification. 3689 concrete trading recommendations analyzed.",
                processed_at="2026-05-22T10:00:00Z",
            ),

            # ─── Telegram: "РБК Крипто" (5000 messages, Feb 2018 — Jul 2020) ───
            ProcessedArticle(
                article_id=900005,
                url="https://t.me/rbccrypto",
                title="Telegram: РБК Крипто (5000 сообщений) — крипто-аналитика от РБК",
                main_strategy_id=5,
                secondary_ids=[1, 2, 3, 4, 6, 7],
                components_extracted=[
                    "btc_dominance_regime", "post_halving_cycle", "rising_wedge_detector",
                    "golden_cross_signal", "google_trends_exhaustion", "trade_war_btc_hedge",
                    "fib_ema_support_zone", "altcoin_lag_reversion", "mining_difficulty_reversal",
                    "ico_selling_pressure", "exchange_listing_pump", "ieo_launch_momentum",
                    "psychological_level_break", "new_pair_first_trade", "partnership_news_fade",
                    "fake_volume_filter", "tether_depeg_risk", "ponzi_liquidation_tracker",
                    "options_expiry_vol", "regulatory_price_impact", "death_count_contrarian",
                    "vix_btc_lag_correlation", "btc_gold_crisis_divergence", "sp500_btc_correlation",
                    "whale_wallet_tracker", "local_premium_detector", "ema200_stop_loss",
                    "btc_denominated_pnl", "institutional_futures_demand", "mining_cost_floor",
                    "hashrate_price_predictor", "altcoin_rotation_signal", "exchange_hack_risk",
                    "wash_trading_filter", "flash_loan_attack_shield", "covid_impact_chain",
                    "fed_dollar_weakness", "stablecoin_ecosystem",
                ],
                branch_impact="Sentiment(5) dominant: regulatory/macro/whale tracking. Trend(1): halving cycles, golden cross, BTC dominance. Mean Reversion(2): Fib zones, difficulty reversal. Breakout(3): listing pumps, IEO momentum. StatArb(4): fake volume, Tether depeg. Risk(6): mining floors, hashrate model, exchange risk. Execution(7): wash trading filter, flash loan defense.",
                evolution_summary="5000-message crypto analysis corpus from RBK-Crypto (Feb 2018 — Jul 2020). 37 new evolutionary components: BTC cycle analysis (halving, dominance, golden cross), crypto-specific momentum (listing pump, IEO, breakout), risk signals (Ponzi liquidation, Tether depeg, fake volume), macro correlation (VIX-BTC lag, S&P500, gold divergence, Fed/USD), on-chain analytics (whale tracking, hashrate pricing, mining cost floor). 10 analyst profiles extracted.",
                processed_at="2026-05-25T12:00:00Z",
            ),

            # ─── Batch 4: 50 new sources (MQL5 2025-2026 + research + communities) ───

            # MQL5 Neural Networks Series (10 articles)
            ProcessedArticle(
                article_id=20935, url="https://www.mql5.com/ru/articles/20935",
                title="Пространственно-управляемая агрегация рыночных событий",
                main_strategy_id=7, secondary_ids=[5],
                components_extracted=["spatial_event_aggregation"],
                branch_impact="ML(7): spatial aggregation of multi-scale market events",
                evolution_summary="Spatial event aggregation for multi-scale market windows.",
                processed_at="2026-06-01T10:00:00Z",
            ),
            ProcessedArticle(
                article_id=20960, url="https://www.mql5.com/ru/articles/20960",
                title="Возмущённые модели пространства состояний для рыночной динамики",
                main_strategy_id=7, secondary_ids=[1],
                components_extracted=["perturbed_ssm"],
                branch_impact="ML(7): state space model with perturbations for global+local dynamics",
                evolution_summary="Perturbed SSM combining global dynamics accumulation with local micro-changes.",
                processed_at="2026-06-01T10:01:00Z",
            ),
            ProcessedArticle(
                article_id=22782, url="https://www.mql5.com/ru/articles/22782",
                title="Принятие торговых решений с учётом неопределённости (UncAD)",
                main_strategy_id=7, secondary_ids=[6],
                components_extracted=["uncertainty_quantification", "uncad_decision_engine"],
                branch_impact="ML(7)+Risk(6): uncertainty encoder + adaptive threshold for trade decisions",
                evolution_summary="UncAD framework adapted for algorithmic trading with market state distribution.",
                processed_at="2026-06-01T10:02:00Z",
            ),
            ProcessedArticle(
                article_id=21792, url="https://www.mql5.com/ru/articles/21792",
                title="Cross-Attention для анализа длинных последовательностей рынка (STCA)",
                main_strategy_id=7, secondary_ids=[1],
                components_extracted=["stca_long_sequence"],
                branch_impact="ML(7): STCA mechanism for processing long market sequences efficiently",
                evolution_summary="Stacked Target-to-History Cross Attention for long sequence analysis.",
                processed_at="2026-06-01T10:03:00Z",
            ),
            ProcessedArticle(
                article_id=21681, url="https://www.mql5.com/ru/articles/21681",
                title="Единая архитектура взаимодействия рыночных признаков и контекста",
                main_strategy_id=7, secondary_ids=[5],
                components_extracted=["unified_feature_context"],
                branch_impact="ML(7): unified architecture merging market features with trading context",
                evolution_summary="Feature-context interaction architecture for integrated market analysis.",
                processed_at="2026-06-01T10:04:00Z",
            ),
            ProcessedArticle(
                article_id=22344, url="https://www.mql5.com/ru/articles/22344",
                title="Поиск устойчивых закономерностей в разнородных данных ($100→$210)",
                main_strategy_id=7, secondary_ids=[4],
                components_extracted=["robust_pattern_discovery"],
                branch_impact="ML(7)+Breakout(4): robust pattern discovery across heterogeneous data",
                evolution_summary="Robust pattern search yielding $100→$210 on test data Jan-Mar 2026.",
                processed_at="2026-06-01T10:05:00Z",
            ),
            ProcessedArticle(
                article_id=21509, url="https://www.mql5.com/ru/articles/21509",
                title="Масштабируемые трансформеры со структурной декомпозицией признаков",
                main_strategy_id=7, secondary_ids=[1],
                components_extracted=["structural_decomposition"],
                branch_impact="ML(7): scalable transformer with structural feature decomposition",
                evolution_summary="Structural decomposition of features for scalable transformer models.",
                processed_at="2026-06-01T10:06:00Z",
            ),
            ProcessedArticle(
                article_id=21840, url="https://www.mql5.com/ru/articles/21840",
                title="Адаптивное масштабирование представлений (ADS)",
                main_strategy_id=7, secondary_ids=[1, 2],
                components_extracted=["adaptive_repr_scaling"],
                branch_impact="ML(7): ADS adapts representation scale to market volatility regime",
                evolution_summary="Adaptive representation scaling adjusting to volatility conditions.",
                processed_at="2026-06-01T10:07:00Z",
            ),
            ProcessedArticle(
                article_id=20799, url="https://www.mql5.com/ru/articles/20799",
                title="Разностное моделирование рыночной микроструктуры",
                main_strategy_id=5, secondary_ids=[7],
                components_extracted=["diff_microstructure"],
                branch_impact="Sentiment(5): differential microstructure model tick→order flow",
                evolution_summary="Differential modeling of market microstructure from tick data.",
                processed_at="2026-06-01T10:08:00Z",
            ),
            ProcessedArticle(
                article_id=22679, url="https://www.mql5.com/ru/articles/22679",
                title="GDformer: Global Dictionary Cross-Attention для финансовых рядов",
                main_strategy_id=7, secondary_ids=[4],
                components_extracted=["gdformer_global_dict"],
                branch_impact="ML(7): global dictionary of patterns + multi-head cross attention (OpenCL)",
                evolution_summary="GDformer with global pattern dictionary and cross-attention in MQL5/OpenCL.",
                processed_at="2026-06-01T10:09:00Z",
            ),

            # MQL5 Practical Strategies (10 articles)
            ProcessedArticle(
                article_id=22677, url="https://www.mql5.com/ru/articles/22677",
                title="Сеточный советник на дивергенции RSI с риск-менеджером",
                main_strategy_id=2, secondary_ids=[6],
                components_extracted=["rsi_grid_risk_manager"],
                branch_impact="MeanReversion(2)+Risk(6): grid + RSI divergence + independent risk manager",
                evolution_summary="Grid EA with RSI divergence filter and 3-component risk manager.",
                processed_at="2026-06-01T10:10:00Z",
            ),
            ProcessedArticle(
                article_id=22548, url="https://www.mql5.com/ru/articles/22548",
                title="R/S-анализ и индикатор Хёрста в MQL5",
                main_strategy_id=1, secondary_ids=[2, 7],
                components_extracted=["hurst_exponent_indicator"],
                branch_impact="Trend(1): Hurst exponent for regime detection (persistent vs anti-persistent)",
                evolution_summary="Hurst exponent via R/S analysis: alerts on regime change, strategy selection.",
                processed_at="2026-06-01T10:11:00Z",
            ),
            ProcessedArticle(
                article_id=22745, url="https://www.mql5.com/ru/articles/22745",
                title="Категориальная скрытая марковская модель в MQL5",
                main_strategy_id=7, secondary_ids=[1],
                components_extracted=["categorical_hmm"],
                branch_impact="ML(7): categorical HMM for discrete market state prediction",
                evolution_summary="Hidden Markov Model for categorical market state forecasting.",
                processed_at="2026-06-01T10:12:00Z",
            ),
            ProcessedArticle(
                article_id=22502, url="https://www.mql5.com/ru/articles/22502",
                title="Оценка риска по несогласованности представлений",
                main_strategy_id=7, secondary_ids=[6],
                components_extracted=["inconsistency_risk"],
                branch_impact="ML(7)+Risk(6): 3 parallel model outputs → disagreement = risk signal",
                evolution_summary="Risk assessment via representation inconsistency across model branches.",
                processed_at="2026-06-01T10:13:00Z",
            ),
            ProcessedArticle(
                article_id=22391, url="https://www.mql5.com/ru/articles/22391",
                title="Renko/Range/Volume бары и стресс-тесты на пользовательских символах",
                main_strategy_id=3, secondary_ids=[4, 7],
                components_extracted=["custom_symbol_engine"],
                branch_impact="Breakout(3): custom Renko/Range/Volume symbols + synthetic stress tests",
                evolution_summary="Custom symbol engine: Renko, Range, Volume bars with stress testing.",
                processed_at="2026-06-01T10:14:00Z",
            ),
            ProcessedArticle(
                article_id=22211, url="https://www.mql5.com/ru/articles/22211",
                title="Сеточный советник на клеточном автомате с онлайн-обучением",
                main_strategy_id=7, secondary_ids=[2],
                components_extracted=["cellular_grid_ea"],
                branch_impact="ML(7): cellular automaton grid EA with online learning",
                evolution_summary="Grid EA using cellular automaton topology with real-time adaptation.",
                processed_at="2026-06-01T10:15:00Z",
            ),
            ProcessedArticle(
                article_id=19704, url="https://www.mql5.com/ru/articles/19704",
                title="Торгуем опционы без опционов: сложные стратегии",
                main_strategy_id=6, secondary_ids=[4],
                components_extracted=["synthetic_options"],
                branch_impact="Risk(6): synthetic option strategies (straddle, strangle, butterfly)",
                evolution_summary="Emulating complex option strategies through base assets.",
                processed_at="2026-06-01T10:16:00Z",
            ),
            ProcessedArticle(
                article_id=22674, url="https://www.mql5.com/ru/articles/22674",
                title="29-парный портфель с L1-фильтром и VaR-распределением лотов",
                main_strategy_id=6, secondary_ids=[7],
                components_extracted=["l1_var_portfolio"],
                branch_impact="Risk(6)+ML(7): L1 trend filter + parametric VaR lot allocation for 29 pairs",
                evolution_summary="Multi-instrument portfolio with L1 filter and VaR-based position sizing.",
                processed_at="2026-06-01T10:17:00Z",
            ),
            ProcessedArticle(
                article_id=16960, url="https://www.mql5.com/ru/articles/16960",
                title="Прогноз волатильности при помощи Python (GARCH/EGARCH)",
                main_strategy_id=6, secondary_ids=[7],
                components_extracted=["volatility_forecast_py", "garch_regime_switch"],
                branch_impact="Risk(6): GARCH/EGARCH volatility forecast Python→MQL5 signal pipeline",
                evolution_summary="Python volatility forecasting with GARCH models feeding into MQL5.",
                processed_at="2026-06-01T10:18:00Z",
            ),
            ProcessedArticle(
                article_id=22395, url="https://www.mql5.com/ru/articles/22395",
                title="MetaTrader 5: от отладки до защиты EX5 в одной среде",
                main_strategy_id=7, secondary_ids=[],
                components_extracted=["mt5_debug_protection"],
                branch_impact="ML(7): complete MT5 development pipeline debug→test→protect",
                evolution_summary="Full MT5 development lifecycle: debugging, testing, EX5 protection.",
                processed_at="2026-06-01T10:19:00Z",
            ),

            # Research papers: Transformer architectures (5)
            ProcessedArticle(
                article_id=900010, url="https://arxiv.org/abs/2103.12126",
                title="Temporal Fusion Transformer (TFT) for Trading",
                main_strategy_id=7, secondary_ids=[1],
                components_extracted=["temporal_fusion_transformer"],
                branch_impact="ML(7): TFT multi-horizon forecast with attention + variable selection",
                evolution_summary="TFT architecture adapted for financial time series forecasting.",
                processed_at="2026-06-01T10:20:00Z",
            ),
            ProcessedArticle(
                article_id=900011, url="https://arxiv.org/abs/2211.14730",
                title="PatchTST: Patch Time Series Transformer",
                main_strategy_id=7, secondary_ids=[1],
                components_extracted=["patch_tst"],
                branch_impact="ML(7): channel-independent patch-based transformer for time series",
                evolution_summary="PatchTST segments time series into patches for efficient transformer processing.",
                processed_at="2026-06-01T10:21:00Z",
            ),
            ProcessedArticle(
                article_id=900012, url="https://arxiv.org/abs/2012.07436",
                title="Informer: Efficient Transformer for Long Sequence Forecasting",
                main_strategy_id=7, secondary_ids=[],
                components_extracted=["informer_sparse_attention"],
                branch_impact="ML(7): ProbSparse attention O(L log L) for long sequence prediction",
                evolution_summary="Informer with sparse attention for efficient long-range forecasting.",
                processed_at="2026-06-01T10:22:00Z",
            ),
            ProcessedArticle(
                article_id=900013, url="https://arxiv.org/abs/2106.13008",
                title="Autoformer: Decomposition Transformers with Auto-Correlation",
                main_strategy_id=7, secondary_ids=[1],
                components_extracted=["autoformer_decomp"],
                branch_impact="ML(7): auto-correlation + seasonal-trend decomposition inside transformer",
                evolution_summary="Autoformer with built-in decomposition for financial series.",
                processed_at="2026-06-01T10:23:00Z",
            ),
            ProcessedArticle(
                article_id=900014, url="https://arxiv.org/abs/2201.12740",
                title="FEDformer: Frequency Enhanced Decomposed Transformer",
                main_strategy_id=7, secondary_ids=[1],
                components_extracted=["fedformer_freq"],
                branch_impact="ML(7): Fourier/Wavelet frequency mixing in transformer attention",
                evolution_summary="FEDformer using frequency domain for enhanced time series decomposition.",
                processed_at="2026-06-01T10:24:00Z",
            ),

            # Trading communities: practical strategies (10)
            ProcessedArticle(
                article_id=900020, url="https://tradingview.com/wiki/ichimoku",
                title="Ichimoku Cloud Strategy (community consensus)",
                main_strategy_id=1, secondary_ids=[5],
                components_extracted=["ichimoku_cloud"],
                branch_impact="Trend(1): Ichimoku system (Tenkan/Kijun/Chikou/Kumo) for trend detection",
                evolution_summary="Complete Ichimoku Cloud strategy with cross signals and cloud twists.",
                processed_at="2026-06-01T10:25:00Z",
            ),
            ProcessedArticle(
                article_id=900021, url="https://www.harmonictrader.com/",
                title="Harmonic Patterns: Gartley, Butterfly, Bat, Crab",
                main_strategy_id=4, secondary_ids=[2],
                components_extracted=["harmonic_patterns"],
                branch_impact="Breakout(4): auto-detection of harmonic patterns (Gartley/Butterfly/Bat/Crab/Shark)",
                evolution_summary="Automated harmonic pattern detection for reversal/breakout trading.",
                processed_at="2026-06-01T10:26:00Z",
            ),
            ProcessedArticle(
                article_id=900022, url="https://innercircletrader.com/",
                title="Smart Money Concepts: Order Blocks + FVG + Liquidity",
                main_strategy_id=4, secondary_ids=[3],
                components_extracted=["order_block_detector"],
                branch_impact="Breakout(4): ICT concepts — order blocks, fair value gaps, liquidity sweeps",
                evolution_summary="Smart Money Concepts implementation: OB, FVG, liquidity analysis.",
                processed_at="2026-06-01T10:27:00Z",
            ),
            ProcessedArticle(
                article_id=900023, url="https://school.stockcharts.com/wyckoff",
                title="Wyckoff Method: Market Phases",
                main_strategy_id=1, secondary_ids=[2, 3],
                components_extracted=["wyckoff_phases"],
                branch_impact="Trend(1): Wyckoff cycle (Accumulation→Markup→Distribution→Markdown)",
                evolution_summary="Wyckoff phase analysis for identifying market cycle position.",
                processed_at="2026-06-01T10:28:00Z",
            ),
            ProcessedArticle(
                article_id=900024, url="https://elliottwave.com/",
                title="Elliott Wave Theory: Automated Counting",
                main_strategy_id=1, secondary_ids=[4],
                components_extracted=["elliot_wave_counter"],
                branch_impact="Trend(1): automated Elliott Wave counting (impulse 1-5 + correction A-B-C)",
                evolution_summary="Automatic Elliott Wave pattern recognition and counting.",
                processed_at="2026-06-01T10:29:00Z",
            ),
            ProcessedArticle(
                article_id=900025, url="https://volumeprofile.com/",
                title="Supply/Demand Zones from Volume Clusters",
                main_strategy_id=2, secondary_ids=[3, 6],
                components_extracted=["supply_demand_zones"],
                branch_impact="MeanReversion(2): auto-detection of supply/demand zones from volume clusters",
                evolution_summary="Supply and demand zone detection using volume profile clustering.",
                processed_at="2026-06-01T10:30:00Z",
            ),
            ProcessedArticle(
                article_id=900026, url="https://forexfactory.com/session-times",
                title="Trading Session Filter: Asia/London/NY",
                main_strategy_id=5, secondary_ids=[7],
                components_extracted=["session_filter"],
                branch_impact="Sentiment(5): session-based filtering (Asia, London, NY, overlaps)",
                evolution_summary="Session-aware filtering for time-of-day strategy optimization.",
                processed_at="2026-06-01T10:31:00Z",
            ),
            ProcessedArticle(
                article_id=900027, url="https://portfoliovisualizer.com/",
                title="Dynamic Correlation Matrix for Portfolio",
                main_strategy_id=6, secondary_ids=[4],
                components_extracted=["correlation_matrix"],
                branch_impact="Risk(6): rolling window correlation matrix with heatmap visualization",
                evolution_summary="Dynamic correlation tracking between instruments for portfolio risk.",
                processed_at="2026-06-01T10:32:00Z",
            ),
            ProcessedArticle(
                article_id=900028, url="https://tradingview.com/wiki/keltner",
                title="Triple Channel Mean Reversion: Keltner+Bollinger+Donchian",
                main_strategy_id=2, secondary_ids=[3],
                components_extracted=["mean_reversion_bands"],
                branch_impact="MeanReversion(2): triple channel confirmation for mean reversion entries",
                evolution_summary="Combined Keltner + Bollinger + Donchian bands for triple confirmation.",
                processed_at="2026-06-01T10:33:00Z",
            ),
            ProcessedArticle(
                article_id=900029, url="https://tradingview.com/wiki/divergence",
                title="Multi-TF Momentum Divergence Scanner",
                main_strategy_id=2, secondary_ids=[4, 5],
                components_extracted=["momentum_divergence"],
                branch_impact="MeanReversion(2): 3-timeframe divergence (RSI+MACD+Stochastic coincidence)",
                evolution_summary="Multi-timeframe momentum divergence detection across 3 indicators.",
                processed_at="2026-06-01T10:34:00Z",
            ),

            # Quantitative finance research (5)
            ProcessedArticle(
                article_id=900030, url="https://arxiv.org/abs/quant-ph/kalman",
                title="Kalman Filter for Dynamic Fair Price Tracking",
                main_strategy_id=2, secondary_ids=[7],
                components_extracted=["kalman_filter_price"],
                branch_impact="MeanReversion(2): Kalman filter for dynamic fair price estimation",
                evolution_summary="Kalman filter tracking fair price with noise reduction.",
                processed_at="2026-06-01T10:35:00Z",
            ),
            ProcessedArticle(
                article_id=900031, url="https://arxiv.org/abs/1507.02822",
                title="Hawkes Process for Market Event Clustering",
                main_strategy_id=5, secondary_ids=[7],
                components_extracted=["hawkes_process"],
                branch_impact="Sentiment(5): self-exciting Hawkes process for event clustering in markets",
                evolution_summary="Hawkes process models clustering of market events (cascade detection).",
                processed_at="2026-06-01T10:36:00Z",
            ),
            ProcessedArticle(
                article_id=900032, url="https://en.wikipedia.org/wiki/PCA",
                title="PCA Factor Model for Market Drivers",
                main_strategy_id=6, secondary_ids=[7],
                components_extracted=["pca_factor_model"],
                branch_impact="Risk(6): PCA extracts 3-5 principal market drivers from correlated assets",
                evolution_summary="Principal Component Analysis for identifying dominant market factors.",
                processed_at="2026-06-01T10:37:00Z",
            ),
            ProcessedArticle(
                article_id=900033, url="https://en.wikipedia.org/wiki/VaR",
                title="VaR/CVaR Tail Risk Engine",
                main_strategy_id=6, secondary_ids=[],
                components_extracted=["var_cvar_risk", "sharpe_sortino_calmar"],
                branch_impact="Risk(6): VaR + CVaR + Sharpe + Sortino + Calmar + Omega ratio suite",
                evolution_summary="Complete risk metric suite: VaR, CVaR, and 4 risk-adjusted return ratios.",
                processed_at="2026-06-01T10:38:00Z",
            ),
            ProcessedArticle(
                article_id=900034, url="https://quantpedia.com/walk-forward",
                title="Walk-Forward Optimization + Regime-Aware Sizing",
                main_strategy_id=7, secondary_ids=[6, 1, 2],
                components_extracted=["walk_forward_optimizer", "regime_aware_sizing"],
                branch_impact="ML(7)+Risk(6): WF optimization with regime-dependent position sizing",
                evolution_summary="Walk-forward parameter optimization combined with regime-aware sizing.",
                processed_at="2026-06-01T10:39:00Z",
            ),

            # ─── Batch 5: MQL5 June 2026 + signal quality + portfolio theory ───

            ProcessedArticle(
                article_id=22933, url="https://www.mql5.com/ru/articles/22933",
                title="Принятие торговых решений с учётом неопределённости (UncAD, Окончание)",
                main_strategy_id=7, secondary_ids=[6],
                components_extracted=["uncad_adaptive_threshold"],
                branch_impact="ML(7)+Risk(6): adaptive confidence threshold — model decides when NOT to trade",
                evolution_summary="UncAD conclusion: adaptive threshold for uncertainty-aware trade decisions.",
                processed_at="2026-06-18T12:00:00Z",
            ),
            ProcessedArticle(
                article_id=21527, url="https://www.mql5.com/ru/articles/21527",
                title="Адаптивная факторная токенизация (MTmixAtt)",
                main_strategy_id=7, secondary_ids=[1],
                components_extracted=["mtmixatt_tokenizer"],
                branch_impact="ML(7): multi-scale attention mixing for market factor tokenization",
                evolution_summary="MTmixAtt: adaptive factor tokenization with multi-scale attention mixing.",
                processed_at="2026-06-18T12:01:00Z",
            ),
            ProcessedArticle(
                article_id=22816, url="https://www.mql5.com/ru/articles/22816",
                title="TradeMux: институциональные Python-пайплайны к терминалам и брокерам",
                main_strategy_id=7, secondary_ids=[5],
                components_extracted=["trademux_backbone"],
                branch_impact="ML(7)+Sentiment(5): unified API backbone connecting Python quant pipelines to MT5/IBKR/Binance",
                evolution_summary="TradeMux: institutional-grade Python pipeline connecting to multiple brokers.",
                processed_at="2026-06-18T12:02:00Z",
            ),
            ProcessedArticle(
                article_id=21690, url="https://www.mql5.com/ru/articles/21690",
                title="Архитектура коллективных торговых решений ИИ-агентов",
                main_strategy_id=7, secondary_ids=[5, 6],
                components_extracted=["collective_ai_agents"],
                branch_impact="ML(7)+Risk(6): N independent AI agents vote → consensus → trade. Reduces single-model risk.",
                evolution_summary="Collective AI agent architecture: voting-based consensus for trade decisions.",
                processed_at="2026-06-18T12:03:00Z",
            ),
            ProcessedArticle(
                article_id=17531, url="https://www.mql5.com/ru/articles/17531",
                title="Прогнозируем Ренко-бары при помощи ИИ CatBoost",
                main_strategy_id=7, secondary_ids=[3],
                components_extracted=["catboost_renko"],
                branch_impact="ML(7)+Breakout(3): gradient boosting (CatBoost) for Renko bar prediction with feature importance",
                evolution_summary="CatBoost model predicting Renko bars with feature importance analysis.",
                processed_at="2026-06-18T12:04:00Z",
            ),

            # Signal quality system (internal development)
            ProcessedArticle(
                article_id=900040, url="internal://signal-quality-gate",
                title="Signal Quality Gate — 7-check auto-filter system",
                main_strategy_id=6, secondary_ids=[7],
                components_extracted=["signal_quality_gate", "expected_value_calc", "signal_tier_system"],
                branch_impact="Risk(6): 7-check quality gate (TP/SL, R:R, WEF, provider WR, duplicates, direction). Tiers: excellent/good/average/weak/rejected.",
                evolution_summary="Internal development: signal quality gate with 7 automated checks and tier classification.",
                processed_at="2026-06-18T12:05:00Z",
            ),

            # Portfolio theory (research papers)
            ProcessedArticle(
                article_id=900041, url="https://arxiv.org/abs/0904.2592",
                title="Black-Litterman + Risk Parity + HRP portfolio models",
                main_strategy_id=6, secondary_ids=[7],
                components_extracted=["black_litterman", "risk_parity_portfolio", "hierarchical_risk_parity"],
                branch_impact="Risk(6): 3 advanced portfolio models — Bayesian (BL), equal risk contribution, hierarchical clustering",
                evolution_summary="Three portfolio optimization models: Black-Litterman, Risk Parity, and HRP.",
                processed_at="2026-06-18T12:06:00Z",
            ),

            # Market microstructure (research)
            ProcessedArticle(
                article_id=900042, url="https://arxiv.org/abs/market-microstructure",
                title="Order Flow Imbalance + Trade Intensity + Price Impact models",
                main_strategy_id=5, secondary_ids=[4, 6],
                components_extracted=["order_flow_imbalance", "trade_intensity_model", "price_impact_model"],
                branch_impact="Sentiment(5): 3 microstructure models — order flow, trade clustering, volume-price impact",
                evolution_summary="Market microstructure: order flow imbalance, trade intensity, and price impact models.",
                processed_at="2026-06-18T12:07:00Z",
            ),

            # Advanced regime detection (composite)
            ProcessedArticle(
                article_id=900043, url="internal://regime-detection-v2",
                title="Advanced Regime Detection: HMM + TSI + Multi-Asset",
                main_strategy_id=1, secondary_ids=[2, 6, 7],
                components_extracted=["volatility_regime_hmm", "trend_strength_index", "multi_asset_regime"],
                branch_impact="Trend(1)+Risk(6): 3-state volatility HMM, composite TSI (ADX+ATR+MA+volume), multi-asset regime consensus",
                evolution_summary="Advanced regime detection: 3 complementary approaches for robust market state classification.",
                processed_at="2026-06-18T12:08:00Z",
            ),
        ]

    def record(
        self,
        article_id: int,
        url: str,
        title: str,
        main_strategy_id: int,
        secondary_ids: list[int],
        components_extracted: list[str],
        branch_impact: str,
        evolution_summary: str,
    ) -> ProcessedArticle:
        """Record a newly processed article."""
        # Check if already processed
        if any(a.article_id == article_id for a in self.articles):
            logger.info(f"Article {article_id} already processed, skipping")
            existing = next(a for a in self.articles if a.article_id == article_id)
            return existing

        entry = ProcessedArticle(
            article_id=article_id,
            url=url,
            title=title,
            main_strategy_id=main_strategy_id,
            secondary_ids=secondary_ids,
            components_extracted=components_extracted,
            branch_impact=branch_impact,
            evolution_summary=evolution_summary,
            processed_at=datetime.now(timezone.utc).isoformat(),
        )
        self.articles.append(entry)
        self._save()
        logger.info(f"Article #{article_id} processed: {title} → Strategy ID {main_strategy_id}")
        return entry

    def is_processed(self, article_id: int) -> bool:
        return any(a.article_id == article_id for a in self.articles)

    def get_all(self) -> list[dict]:
        return [
            {
                "article_id": a.article_id,
                "url": a.url,
                "title": a.title,
                "main_strategy_id": a.main_strategy_id,
                "secondary_ids": a.secondary_ids,
                "components_extracted": a.components_extracted,
                "branch_impact": a.branch_impact,
                "evolution_summary": a.evolution_summary,
                "processed_at": a.processed_at,
            }
            for a in self.articles
        ]

    def get_stats(self) -> dict:
        total = len(self.articles)
        by_strategy: dict[int, int] = {}
        all_components: set[str] = set()
        for a in self.articles:
            by_strategy[a.main_strategy_id] = by_strategy.get(a.main_strategy_id, 0) + 1
            all_components.update(a.components_extracted)
        return {
            "total_articles_processed": total,
            "articles_by_strategy_id": by_strategy,
            "total_unique_components": len(all_components),
            "component_list": sorted(all_components),
        }


# Singleton
article_log = ArticleEvolutionLog()

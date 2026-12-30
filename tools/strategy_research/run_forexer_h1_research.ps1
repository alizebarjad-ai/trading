[CmdletBinding()]
param(
    [ValidateSet("all", "forex", "gold")]
    [string]$Asset = "all",
    [int]$Trials = 15,
    [int]$WalkForwardFolds = 3
)

$ErrorActionPreference = "Stop"
$families = @(
    "trend_following",
    "momentum",
    "breakout",
    "mean_reversion",
    "asia_range_breakout",
    "price_action",
    "session_adr",
    "adx_trend"
)

$root = (Get-Location).Path
$logDir = Join-Path $root "reports/strategy_runs/forexer_research"
New-Item -ItemType Directory -Force -Path $logDir | Out-Null
$stamp = Get-Date -Format "yyyyMMdd-HHmmss"
$log = Join-Path $logDir "batch-$stamp.jsonl"

$markets = @()
if ($Asset -in @("all", "forex")) {
    $markets += [pscustomobject]@{
        Name = "forex"
        Symbols = "EUR-USD,GBP-USD,USD-JPY"
        Config = "configs/research/forexer_forex_1h.json"
    }
}
if ($Asset -in @("all", "gold")) {
    $markets += [pscustomobject]@{
        Name = "gold"
        Symbols = "XAU-USD"
        Config = "configs/research/forexer_gold_1h.json"
    }
}

foreach ($market in $markets) {
    foreach ($family in $families) {
        Write-Host "[RUN] $($market.Name) / $family"
        $commandArgs = @(
            "-m", "uv", "run", "--python", "3.13", "--package", "aat-strategy-lab",
            "python", "-m", "aat_strategy_lab", "research",
            "--symbols", $market.Symbols,
            "--timeframe", "1h",
            "--family", $family,
            "--trials", "$Trials",
            "--walk-forward-folds", "$WalkForwardFolds",
            "--seed", "42",
            "--market-config", $market.Config,
            "--root", "strategies/forexer_research",
            "--reports-root", "reports/strategy_runs/forexer_research",
            "--no-llm"
        )
        & py @commandArgs 2>&1 | Tee-Object -FilePath $log -Append
        if ($LASTEXITCODE -ne 0) {
            throw "Research failed for $($market.Name) / $family (exit $LASTEXITCODE). Log: $log"
        }
    }
}

Write-Host "[COMPLETE] Research batch finished. Log: $log"
Write-Host "Results are persisted in the strategy database and reports directory."

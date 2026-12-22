param([switch]$Quick)
$ErrorActionPreference='Stop'
$paper=Join-Path $PSScriptRoot 'draft/paper'
$parentRoot=Split-Path -Parent $PSScriptRoot
$live=Join-Path $parentRoot 'paper'
if ((Test-Path -LiteralPath (Join-Path $parentRoot 'code/paper_pipeline.py')) -and (Test-Path -LiteralPath (Join-Path $live 'main.tex'))) {
    $paper=$live
}
$log=Join-Path $PSScriptRoot 'logs'
[void](New-Item -ItemType Directory -Force -Path $log)
Push-Location $paper
try {
    function Invoke-PaperTypesetting([string]$pass) {
        $logpath=Join-Path $log ($pass+'.txt')
        & xelatex -file-line-error -interaction=nonstopmode -halt-on-error main.tex > $logpath
        if ($LASTEXITCODE -ne 0) {
            Get-Content -LiteralPath $logpath -Tail 38 -Encoding UTF8
            throw 'XeLaTeX compilation failed'
        }
    }
    Invoke-PaperTypesetting 'first'
    if (!$Quick) {
        & bibtex main > (Join-Path $log 'bibtex.txt')
        if ($LASTEXITCODE -ne 0) { throw 'BibTeX failed' }
        Invoke-PaperTypesetting 'second'
        Invoke-PaperTypesetting 'third'
    }
    Select-String -LiteralPath 'main.log' -Pattern 'Overfull|undefined|Missing character|multiply defined|Warning:|Output written' | Select-Object -Last 16 | ForEach-Object {$_.Line}
} finally {Pop-Location}

if ($paper -eq $live) {
    $dest=Join-Path $PSScriptRoot 'draft/paper'
    foreach ($name in 'main.tex','main.bbl','main.blg','main.log','main.aux','main.out','main.pdf','math_commands.tex','references.bib') {
        Copy-Item -LiteralPath (Join-Path $live $name) -Destination $dest -Force
    }
    Get-ChildItem -LiteralPath (Join-Path $live 'sections') -Filter '*.tex' | Copy-Item -Destination (Join-Path $dest 'sections') -Force
    foreach ($name in 'fig_dispatch_framework.tex','fig_vehicle_trace.tex','fig_nearest_pairs.tex','fig_scene.pdf','fig_suzhou_four_scenes.pdf') {
        Copy-Item -LiteralPath (Join-Path $parentRoot ('figures/'+$name)) -Destination (Join-Path $PSScriptRoot 'draft/figures') -Force
    }
}

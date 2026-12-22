$ErrorActionPreference='Stop'
$figdir = Join-Path $PSScriptRoot 'draft/figures'
$log = Join-Path $PSScriptRoot 'logs'
[void](New-Item -ItemType Directory -Force -Path $log)
Push-Location $log
try {
    foreach($f in 'fig_dispatch_framework','fig_nearest_pairs','fig_vehicle_trace') {
        $parentRoot=Split-Path -Parent $PSScriptRoot
        $isLive=Test-Path -LiteralPath (Join-Path $parentRoot 'code/paper_pipeline.py')
        if ($isLive) {Copy-Item -LiteralPath (Join-Path $parentRoot "figures/$f.tex") -Destination $figdir -Force}
        $template = @"
\documentclass[border=2pt]{standalone}
\usepackage[UTF8]{ctex}
\usepackage{tikz,amsmath,amssymb}
\usetikzlibrary{arrows.meta,positioning,shapes.geometric,fit,calc,matrix,backgrounds}
\begin{document}
\input{../draft/figures/$f.tex}
\end{document}
"@
        $template | Set-Content -LiteralPath "$f.tex" -Encoding UTF8
        & xelatex -file-line-error -interaction=nonstopmode -halt-on-error "$f.tex" > "$f.txt"
        if ($LASTEXITCODE -ne 0) { Get-Content -LiteralPath "$f.txt" -Tail 12; throw 'Figure failed' }
        Copy-Item -LiteralPath "$f.pdf" -Destination $figdir -Force
        if ($isLive) {Copy-Item -LiteralPath "$f.pdf" -Destination (Join-Path $parentRoot 'figures') -Force}
    }
} finally {Pop-Location}

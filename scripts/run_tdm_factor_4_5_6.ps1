param(
    [int[]]$Factors = @(7, 8),
    [string]$RtlFile = "E:\verilog\pillarnest\rtl\hw_kitti_1oc_32maxpoint\pfn_perpt.v",
    [string]$CreateProjectScript = "E:\verilog\pillarnest\scripts\create_kitti_1oc_32max.ps1",
    [string]$ProjectDir = "E:\verilog\board\vivado\kitti_1oc_32max",
    [string]$VivadoTcl = "E:\verilog\board\vivado\kitti_1oc_32max\setup_1oc_32max_bd_ooc.tcl",
    [string]$VivadoJournal = "E:\verilog\board\vivado\kitti_1oc_32max\vivado_32max.jou",
    [string]$VivadoLog = "E:\verilog\board\vivado\kitti_1oc_32max\vivado_32max.log",
    [string]$ResultDir = "E:\verilog\board\vivado\kitti_1oc_32max\tdm_factor_runs"
)

$ErrorActionPreference = "Stop"

function Assert-FileExists {
    param([string]$Path)

    if (-not (Test-Path -LiteralPath $Path -PathType Leaf)) {
        throw "File not found: $Path"
    }
}

function Set-TdmFactor {
    param(
        [string]$Path,
        [int]$Factor
    )

    $text = Get-Content -LiteralPath $Path -Raw
    $pattern = '(?m)^(\s*localparam\s+integer\s+TDM_FACTOR\s*=\s*)\d+(\s*;)'
    if ($text -notmatch $pattern) {
        throw "Could not find 'localparam integer TDM_FACTOR = <number>;' in $Path"
    }

    $updated = [regex]::Replace(
        $text,
        $pattern,
        { param($m) $m.Groups[1].Value + $Factor + $m.Groups[2].Value },
        1
    )
    Set-Content -LiteralPath $Path -Value $updated -NoNewline
}

function Assert-TdmFactor {
    param(
        [string]$Path,
        [int]$Factor
    )

    Assert-FileExists -Path $Path

    $line = Select-String -Path $Path -Pattern 'localparam\s+integer\s+TDM_FACTOR\s*=\s*(\d+)\s*;' | Select-Object -First 1
    if ($null -eq $line) {
        throw "Could not find TDM_FACTOR in $Path"
    }

    $actual = [int]$line.Matches[0].Groups[1].Value
    if ($actual -ne $Factor) {
        throw "TDM_FACTOR mismatch in $Path. Expected $Factor, found $actual"
    }

    Write-Host "Verified $Path has TDM_FACTOR = $Factor"
}

function Invoke-Checked {
    param(
        [string]$Name,
        [scriptblock]$Command
    )

    Write-Host "[$(Get-Date -Format 'yyyy-MM-dd HH:mm:ss')] START $Name"
    & $Command
    if ($LASTEXITCODE -ne 0) {
        throw "$Name failed with exit code $LASTEXITCODE"
    }
    Write-Host "[$(Get-Date -Format 'yyyy-MM-dd HH:mm:ss')] DONE  $Name"
}

function New-SanitizedCreateProjectScript {
    param(
        [string]$SourceScript,
        [string]$DestinationScript
    )

    Assert-FileExists -Path $SourceScript

    $lines = Get-Content -LiteralPath $SourceScript
    $filtered = foreach ($line in $lines) {
        if ($line -match '^\s*powershell\s+-ExecutionPolicy\s+Bypass\s+-File\s+E:\\verilog\\pillarnest\\scripts\\create_kitti_1oc_32max\.ps1\s*$') {
            continue
        }
        if ($line -match '^\s*vivado\s+-mode\s+batch\s+-source\s+E:\\verilog\\board\\vivado\\kitti_1oc_32max\\setup_32max_and_build\.tcl\s+-journal\s+E:\\verilog\\board\\vivado\\kitti_1oc_32max\\vivado_32max\.jou\s+-log\s+E:\\verilog\\board\\vivado\\kitti_1oc_32max\\vivado_32max\.log\s*$') {
            continue
        }
        $line
    }

    Set-Content -LiteralPath $DestinationScript -Value $filtered
    Write-Host "Created sanitized create-project script: $DestinationScript"
}

function Save-ImplementationUtilization {
    param(
        [string]$ProjectDir,
        [string]$RunDir,
        [int]$Factor
    )

    $projectFile = Join-Path $ProjectDir "project_1.xpr"
    Assert-FileExists -Path $projectFile

    $projectDirTcl = ($ProjectDir -replace "\\", "/")
    $runDirTcl = ($RunDir -replace "\\", "/")
    $utilTcl = Join-Path $RunDir "write_impl_utilization_tdm${Factor}.tcl"
    $utilRpt = Join-Path $RunDir "implementation_utilization_tdm${Factor}.rpt"
    $utilJournal = Join-Path $RunDir "implementation_utilization_tdm${Factor}.jou"
    $utilLog = Join-Path $RunDir "implementation_utilization_tdm${Factor}.log"

    $tcl = @"
set project_dir {$projectDirTcl}
set out_dir {$runDirTcl}
open_project [file join `$project_dir project_1.xpr]
open_run impl_1
report_utilization -hierarchical -file [file join `$out_dir implementation_utilization_tdm${Factor}.rpt]
close_project
"@

    Set-Content -LiteralPath $utilTcl -Value $tcl

    Invoke-Checked -Name "implementation utilization report" -Command {
        vivado -mode batch -source $utilTcl -journal $utilJournal -log $utilLog
    }

    if (-not (Test-Path -LiteralPath $utilRpt -PathType Leaf)) {
        throw "Implementation utilization report was not created: $utilRpt"
    }

    $implRunDir = Join-Path $ProjectDir "project_1.runs\impl_1"
    if (Test-Path -LiteralPath $implRunDir -PathType Container) {
        $autoReports = Get-ChildItem -LiteralPath $implRunDir -Recurse -File |
            Where-Object { $_.Name -match '(?i)util.*\.(rpt|txt)$' }

        foreach ($report in $autoReports) {
            $dest = Join-Path $RunDir ("auto_" + $report.Name)
            Copy-Item -LiteralPath $report.FullName -Destination $dest -Force
        }
    }

    Write-Host "Saved implementation utilization report to: $utilRpt"
}

Assert-FileExists -Path $RtlFile
Assert-FileExists -Path $CreateProjectScript
Assert-FileExists -Path $VivadoTcl

$rtlDir = Split-Path -Parent $RtlFile
$packedIpRtlFile = Join-Path $ProjectDir "ip_repo\voxelize_kitti_1oc\src\pfn_perpt.v"

New-Item -ItemType Directory -Force -Path $ResultDir | Out-Null

$timestamp = Get-Date -Format "yyyyMMdd_HHmmss"
$cleanCreateProjectScript = Join-Path $ResultDir "create_kitti_1oc_32max.sanitized.ps1"
New-SanitizedCreateProjectScript -SourceScript $CreateProjectScript -DestinationScript $cleanCreateProjectScript

$backup = Join-Path $ResultDir ("pfn_perpt.before_tdm_sweep.$timestamp.v")
Copy-Item -LiteralPath $RtlFile -Destination $backup -Force
Write-Host "Backed up RTL file to: $backup"

foreach ($factor in $Factors) {
    $runDir = Join-Path $ResultDir ("tdm_factor_$factor")
    New-Item -ItemType Directory -Force -Path $runDir | Out-Null

    $transcript = Join-Path $runDir ("run_$timestamp.log")
    Start-Transcript -LiteralPath $transcript -Force | Out-Null

    try {
        Write-Host ""
        Write-Host "============================================================"
        Write-Host "Running TDM_FACTOR = $factor"
        Write-Host "============================================================"

        Set-TdmFactor -Path $RtlFile -Factor $factor
        Assert-TdmFactor -Path $RtlFile -Factor $factor

        Invoke-Checked -Name "create_kitti_1oc_32max.ps1" -Command {
            powershell -ExecutionPolicy Bypass -File $cleanCreateProjectScript -Rtl32Dir $rtlDir
        }

        Assert-TdmFactor -Path $packedIpRtlFile -Factor $factor

        Invoke-Checked -Name "vivado build" -Command {
            vivado -mode batch -source $VivadoTcl -journal $VivadoJournal -log $VivadoLog
        }

        Save-ImplementationUtilization -ProjectDir $ProjectDir -RunDir $runDir -Factor $factor

        if (Test-Path -LiteralPath $VivadoJournal) {
            Copy-Item -LiteralPath $VivadoJournal -Destination (Join-Path $runDir "vivado_32max_tdm${factor}.jou") -Force
        }
        if (Test-Path -LiteralPath $VivadoLog) {
            Copy-Item -LiteralPath $VivadoLog -Destination (Join-Path $runDir "vivado_32max_tdm${factor}.log") -Force
        }

        Copy-Item -LiteralPath $RtlFile -Destination (Join-Path $runDir "pfn_perpt_tdm${factor}.v") -Force
        Write-Host "Saved run artifacts to: $runDir"
    }
    finally {
        Stop-Transcript | Out-Null
    }
}

Write-Host ""
Write-Host "All runs completed. Results are in: $ResultDir"
Write-Host "Original RTL backup is: $backup"


# powershell -ExecutionPolicy Bypass -File E:\verilog\pillarnest\scripts\run_tdm_factor_4_5_6.ps1
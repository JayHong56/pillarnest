[CmdletBinding()]
param(
    [string]$SourceProjectDir = "E:\verilog\board\vivado\kitti_1oc_32max_test",
    [string]$TargetProjectDir = "E:\verilog\board\vivado\kitti_1oc_32max",
    [string]$BoardIpDir = "E:\verilog\board\IP",
    [string]$SourceVoxelIpDir = "E:\verilog\board\IP\voxelize_kitti_2oc_test",
    [string]$Rtl32Dir = "E:\verilog\pillarnest\rtl\hw_kitti_1oc_32maxpoint",
    [string]$Vivado = "vivado",
    [switch]$SkipVivadoUpdate
)

Set-StrictMode -Version Latest
$ErrorActionPreference = "Stop"
$Utf8NoBom = New-Object System.Text.UTF8Encoding($false)

$OldVoxelIpName = "voxelize_wrapper_kitti_v1_1"
$NewVoxelIpName = "voxelize_wrapper_kitti_1oc_32max_v1_1"
$OldVoxelIpVlnv = "xilinx.com:user:${OldVoxelIpName}:1.0"
$NewVoxelIpVlnv = "xilinx.com:user:${NewVoxelIpName}:1.0"

function Assert-Dir([string]$Path) {
    if (!(Test-Path -LiteralPath $Path -PathType Container)) {
        throw "Directory not found: $Path"
    }
}

function Write-Utf8NoBom([string]$Path, [string]$Text) {
    [System.IO.File]::WriteAllText($Path, $Text, $Utf8NoBom)
}

function Remove-DirInside([string]$Path, [string]$Root) {
    $fullPath = [System.IO.Path]::GetFullPath($Path)
    $fullRoot = [System.IO.Path]::GetFullPath($Root)
    if (!$fullPath.StartsWith($fullRoot, [System.StringComparison]::OrdinalIgnoreCase)) {
        throw "Refusing to remove path outside root. Path=$fullPath Root=$fullRoot"
    }
    if (Test-Path -LiteralPath $fullPath) {
        Remove-Item -LiteralPath $fullPath -Recurse -Force
    }
}

Assert-Dir $SourceProjectDir
Assert-Dir $BoardIpDir
Assert-Dir $SourceVoxelIpDir
Assert-Dir $Rtl32Dir

$projectAlreadyExists = Test-Path -LiteralPath (Join-Path $TargetProjectDir "project_1.xpr")
if ($projectAlreadyExists) {
    Write-Host "Updating existing Vivado project: $TargetProjectDir"
} else {
    if (Test-Path -LiteralPath $TargetProjectDir) {
        $children = @(Get-ChildItem -Force -LiteralPath $TargetProjectDir)
        if ($children.Count -ne 0) {
            throw "Target directory exists but has no project_1.xpr, refusing to overwrite: $TargetProjectDir"
        }
    } else {
        New-Item -ItemType Directory -Path $TargetProjectDir | Out-Null
    }

    Write-Host "Creating Vivado project clone..."
    $copyItems = Get-ChildItem -Force -LiteralPath $SourceProjectDir
    foreach ($item in $copyItems) {
        Copy-Item -LiteralPath $item.FullName -Destination $TargetProjectDir -Recurse -Force
    }

    $oldSlash = ($SourceProjectDir -replace "\\", "/")
    $newSlash = ($TargetProjectDir -replace "\\", "/")
    $xprFile = Join-Path $TargetProjectDir "project_1.xpr"
    $xprText = Get-Content -LiteralPath $xprFile -Raw
    $xprText = $xprText.Replace($oldSlash, $newSlash)
    $xprText = $xprText.Replace($SourceProjectDir, $TargetProjectDir)
    Write-Utf8NoBom $xprFile $xprText
}

$sourceBdDir = Join-Path $SourceProjectDir "project_1.srcs\sources_1\bd\design_1"
$targetBdDir = Join-Path $TargetProjectDir "project_1.srcs\sources_1\bd\design_1"
if (Test-Path -LiteralPath $sourceBdDir -PathType Container) {
    Write-Host "Refreshing target block design from source project..."
    Remove-DirInside $targetBdDir $TargetProjectDir
    New-Item -ItemType Directory -Path (Split-Path -Parent $targetBdDir) -Force | Out-Null
    Copy-Item -LiteralPath $sourceBdDir -Destination (Split-Path -Parent $targetBdDir) -Recurse -Force

    $oldSlash = ($SourceProjectDir -replace "\\", "/")
    $newSlash = ($TargetProjectDir -replace "\\", "/")
    $bdTextFiles = Get-ChildItem -LiteralPath $targetBdDir -Recurse -File |
        Where-Object { $_.Extension -in @(".bd", ".bda", ".xci", ".xml") }
    foreach ($file in $bdTextFiles) {
        $text = Get-Content -LiteralPath $file.FullName -Raw
        $text = $text.Replace($oldSlash, $newSlash)
        $text = $text.Replace($SourceProjectDir, $TargetProjectDir)
        Write-Utf8NoBom $file.FullName $text
    }
}

$localRepo = Join-Path $TargetProjectDir "ip_repo"
$localVoxelIp = Join-Path $localRepo "voxelize_kitti_1oc"
New-Item -ItemType Directory -Path $localRepo -Force | Out-Null

Write-Host "Repackaging 1oc 32max voxelize IP..."
Remove-DirInside $localVoxelIp $TargetProjectDir
Copy-Item -LiteralPath $SourceVoxelIpDir -Destination $localVoxelIp -Recurse -Force

$ipSrc = Join-Path $localVoxelIp "src"
$rtlFiles = @(
    "fixedpoint.v",
    "float_to_fixed.v",
    "hash_bucket_bram.v",
    "hash_bucket_bram_array.v",
    "hash_bucket_bram_array_shadow.v",
    "hash_bucket_table.v",
    "hash_expire_fifo_sync.v",
    "hash_expire_manager.v",
    "hash_function_multiplicative.v",
    "hash_load_monitor.v",
    "pfe.v",
    "pfe_lutram_cache.v",
    "pfn_dual_widthconv_router.v",
    "pfn_perpt.v",
    "pfn_width_converter.v",
    "voxel_coor_pipe.v",
    "voxel_sdp_bram.v",
    "voxelize.v",
    "voxelize_wrapper_v1_0_S00_AXI.v",
    "voxelize_wrapper_kitti_v1_1.v"
)
foreach ($name in $rtlFiles) {
    $src = Join-Path $Rtl32Dir $name
    $dst = Join-Path $ipSrc $name
    if (!(Test-Path -LiteralPath $src)) {
        throw "RTL file not found: $src"
    }
    Copy-Item -LiteralPath $src -Destination $dst -Force
}

$oldWrapper = Join-Path $ipSrc "${OldVoxelIpName}.v"
$newWrapper = Join-Path $ipSrc "${NewVoxelIpName}.v"
$wrapperText = Get-Content -LiteralPath $oldWrapper -Raw
$wrapperText = $wrapperText.Replace("module $OldVoxelIpName", "module $NewVoxelIpName")
Write-Utf8NoBom $newWrapper $wrapperText

$oldXgui = Join-Path $localVoxelIp "xgui\${OldVoxelIpName}_v1_0.tcl"
$newXgui = Join-Path $localVoxelIp "xgui\${NewVoxelIpName}_v1_0.tcl"
if (Test-Path -LiteralPath $oldXgui) {
    Copy-Item -LiteralPath $oldXgui -Destination $newXgui -Force
}

$staleIpFiles = @(
    (Join-Path $ipSrc "${OldVoxelIpName}.v"),
    (Join-Path $ipSrc "voxelize_wrapper_kitti_v1_0.v"),
    (Join-Path $localVoxelIp "xgui\${OldVoxelIpName}_v1_0.tcl"),
    (Join-Path $localVoxelIp "xgui\voxelize_wrapper_kitti_v1_0_v1_0.tcl")
)
foreach ($staleIpFile in $staleIpFiles) {
    if (Test-Path -LiteralPath $staleIpFile) {
        Remove-Item -LiteralPath $staleIpFile -Force
    }
}

$componentXml = Join-Path $localVoxelIp "component.xml"
[xml]$component = Get-Content -LiteralPath $componentXml -Raw
$ns = New-Object System.Xml.XmlNamespaceManager($component.NameTable)
$ns.AddNamespace("spirit", "http://www.spiritconsortium.org/XMLSchema/SPIRIT/1685-2009")
$ns.AddNamespace("xilinx", "http://www.xilinx.com")
$component.SelectSingleNode("/spirit:component/spirit:name", $ns).InnerText = $NewVoxelIpName
$modelNames = $component.SelectNodes("//spirit:modelName", $ns)
foreach ($modelName in $modelNames) {
    if ($modelName.InnerText -eq $OldVoxelIpName) {
        $modelName.InnerText = $NewVoxelIpName
    }
}
$fileNames = $component.SelectNodes("//spirit:file/spirit:name", $ns)
foreach ($fileName in $fileNames) {
    if ($fileName.InnerText -eq "src/${OldVoxelIpName}.v") {
        $fileName.InnerText = "src/${NewVoxelIpName}.v"
    }
    if ($fileName.InnerText -eq "xgui/${OldVoxelIpName}_v1_0.tcl") {
        $fileName.InnerText = "xgui/${NewVoxelIpName}_v1_0.tcl"
    }
}
$associatedBusifs = $component.SelectNodes("//spirit:value[contains(., 'm_1_axis')]", $ns)
foreach ($associatedBusif in $associatedBusifs) {
    $associatedBusif.InnerText = $associatedBusif.InnerText.Replace(":m_1_axis", "")
}
$nodesToRemove = @()
$nodesToRemove += @($component.SelectNodes("//spirit:busInterface[spirit:name='m_1_axis']", $ns))
$nodesToRemove += @($component.SelectNodes("//spirit:port[starts-with(spirit:name, 'm_1_axis')]", $ns))
foreach ($node in $nodesToRemove) {
    if ($node -and $node.ParentNode) {
        [void]$node.ParentNode.RemoveChild($node)
    }
}
$description = $component.SelectSingleNode("/spirit:component/spirit:description", $ns)
if ($description) { $description.InnerText = "${NewVoxelIpName}_v1_0" }
$componentName = $component.SelectSingleNode("//spirit:parameter[spirit:name='Component_Name']/spirit:value", $ns)
if ($componentName) { $componentName.InnerText = "${NewVoxelIpName}_v1_0" }
$displayName = $component.SelectSingleNode("//xilinx:displayName", $ns)
if ($displayName) { $displayName.InnerText = "${NewVoxelIpName}_v1_0" }
$xmlSettings = New-Object System.Xml.XmlWriterSettings
$xmlSettings.Encoding = $Utf8NoBom
$xmlSettings.Indent = $true
$xmlWriter = [System.Xml.XmlWriter]::Create($componentXml, $xmlSettings)
$component.Save($xmlWriter)
$xmlWriter.Close()


$updateTcl = Join-Path $TargetProjectDir "update_1oc_32max_bd_ooc.tcl"
$updateTclText = @"
set project_dir {$($TargetProjectDir -replace "\\", "/")}
set board_ip_dir {$($BoardIpDir -replace "\\", "/")}
set local_ip_repo [file join `$project_dir ip_repo]
set local_voxel_ip [file join `$local_ip_repo voxelize_kitti_1oc]
set voxel_component [file join `$local_voxel_ip component.xml]
set xpr [file join `$project_dir project_1.xpr]
set voxelize_32max_vlnv {$NewVoxelIpVlnv}
set voxel_cell_name voxelize_wrapper_kit_0

open_project `$xpr
config_ip_cache -disable_cache
catch { config_ip_cache -clear_local_cache }
set_property ip_repo_paths [list `$local_ip_repo `$board_ip_dir E:/verilog/pillarnest] [current_project]

ipx::open_core `$voxel_component
ipx::check_integrity [ipx::current_core]
ipx::save_core [ipx::current_core]
ipx::unload_core [ipx::current_core]

update_ip_catalog -rebuild
if {[llength [get_ipdefs -quiet `$voxelize_32max_vlnv]] == 0} {
    error "32max voxelize IP not found in catalog: `$voxelize_32max_vlnv"
}

set bd_file [get_files -quiet */design_1.bd]
if {[llength `$bd_file] == 0} {
    set bd_file [file join `$project_dir project_1.srcs sources_1 bd design_1 design_1.bd]
}
open_bd_design `$bd_file

set ila_cells [get_bd_cells -quiet -filter {VLNV =~ "xilinx.com:ip:ila:*" || VLNV =~ "xilinx.com:ip:system_ila:*"}]
if {[llength `$ila_cells] > 0} {
    puts "Deleting ILA cells from block design: `$ila_cells"
    delete_bd_objs `$ila_cells
}

set voxel_cell [get_bd_cells -quiet `$voxel_cell_name]
if {[llength `$voxel_cell] == 0} {
    error "BD cell `$voxel_cell_name not found"
}
set cell_vlnv [get_property VLNV `$voxel_cell]
if {`$cell_vlnv ne `$voxelize_32max_vlnv} {
    puts "Rebinding `$voxel_cell_name from `$cell_vlnv to `$voxelize_32max_vlnv"
    set_property VLNV `$voxelize_32max_vlnv `$voxel_cell
}

set voxel_ip [get_ips -quiet design_1_voxelize_wrapper_kit_0_0]
if {[llength `$voxel_ip] > 0} {
    catch { config_ip_cache -remove `$voxel_ip }
    puts "Upgrading BD IP if needed: `$voxel_ip"
    if {[catch { upgrade_ip `$voxel_ip } upgrade_result]} {
        puts "upgrade_ip skipped or failed: `$upgrade_result"
    }
}
catch { config_ip_cache -purge -vlnv `$voxelize_32max_vlnv }

validate_bd_design
save_bd_design

generate_target all [get_files `$bd_file]
make_wrapper -files [get_files `$bd_file] -top -import -force
update_compile_order -fileset sources_1

set all_ooc_runs [get_runs -quiet design_1_*_synth_1]
set ooc_runs {}
foreach run `$all_ooc_runs {
    set run_srcset [get_property SRCSET [get_runs `$run]]
    set run_files {}
    if {`$run_srcset ne ""} {
        set run_files [get_files -quiet -of_objects [get_filesets `$run_srcset]]
    }
    if {[llength `$run_files] == 0} {
        puts "Skipping stale OOC run with no sources: `$run (srcset=`$run_srcset)"
        continue
    }
    lappend ooc_runs `$run
}
if {[llength `$ooc_runs] == 0} {
    error "No valid block-design OOC synth runs found after generate_target"
}
puts "Launching valid OOC runs: `$ooc_runs"
foreach run `$ooc_runs {
    reset_run `$run
}
launch_runs `$ooc_runs -jobs 8
foreach run `$ooc_runs {
    wait_on_run `$run
    set status [get_property STATUS [get_runs `$run]]
    if {![string match "*Complete*" `$status]} {
        error "`$run failed: `$status"
    }
}

puts "Block design regenerated and OOC synthesis completed."
close_project
"@
Write-Utf8NoBom $updateTcl $updateTclText

if (!$SkipVivadoUpdate) {
    Write-Host "Regenerating block design and running OOC synthesis..."
    & $Vivado -mode batch -source $updateTcl `
        -journal (Join-Path $TargetProjectDir "setup_1oc_32max_bd_ooc.jou") `
        -log (Join-Path $TargetProjectDir "setup_1oc_32max_bd_ooc.log")
    if ($LASTEXITCODE -ne 0) {
        throw "Vivado block design/OOC run failed with exit code $LASTEXITCODE"
    }
}

Write-Host "Project path: $TargetProjectDir"
Write-Host "Local 1oc 32max IP: $localVoxelIp"
Write-Host "Local 1oc 32max IP VLNV: $NewVoxelIpVlnv"
Write-Host "Vivado BD/OOC TCL: $updateTcl"


# powershell -ExecutionPolicy Bypass -File E:\verilog\pillarnest\scripts\create_kitti_2oc_32max_ip_only.ps1
# vivado -mode batch -source E:\verilog\board\vivado\kitti_1oc_32max\setup_1oc_32max_bd_ooc.tcl -journal E:\verilog\board\vivado\kitti_1oc_32max\setup_1oc_32max_bd_ooc.jou -log E:\verilog\board\vivado\kitti_1oc_32max\setup_1oc_32max_bd_ooc.log

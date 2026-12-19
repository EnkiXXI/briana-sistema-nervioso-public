param(
 [ValidateSet('Guia','Estado','Vista','Audio','Llamada','InspeccionarAudio','Explorar','Observar','Mirar','Seguir','Codex','Pausa','Rearmar','Tests','Ven','Mirada','Acompanar','Espalda','SimularEspalda','Referencia','Perfil','Mision','Vuelo')]
 [string]$Modo='Estado',
 [ValidateRange(1,600)][int]$Segundos=30,
 [ValidateRange(0,12)][int]$Pasos=0,
 [switch]$AutorizarMovimiento,
 [switch]$Correr,
 [ValidateRange(0.6,1.5)][double]$Altura=1.15,
 [switch]$Planear,
 [switch]$GrabarVuelo,
 [switch]$AcercamientoMCP,
 [switch]$Autonomia,
 [ValidateSet('auto','local','codex')][string]$Perfil='auto',
 [ValidateSet('observe','explore','excursion','look','follow')][string]$Objetivo='observe',
 [string]$Actividad,
 [switch]$HastaColgar
)
$ErrorActionPreference='Stop'
if ($HastaColgar -and $Modo -ne 'Llamada') {throw 'HastaColgar solo se admite en Llamada'}
$marker=Join-Path $PSScriptRoot 'STOP.local.flag'
if ($Modo -eq 'Pausa') {
    [IO.File]::WriteAllText($marker,'stop')
    [IO.File]::WriteAllText((Join-Path $PSScriptRoot 'arm.local.json'),'{"until":0}')
    return
}
if ($Modo -eq 'Rearmar') {
    if (Test-Path -LiteralPath $marker) {Remove-Item -LiteralPath $marker}
    return
}
$cfgFile=Join-Path $PSScriptRoot '.codex\config.toml'
$python=Join-Path $PSScriptRoot '.venv\Scripts\python.exe'
if (-not (Test-Path -LiteralPath $python -PathType Leaf)) {
    if ((Test-Path -LiteralPath $cfgFile) -and ((Get-Content -LiteralPath $cfgFile -Raw) -match "(?m)^command = '([^']*python(?:\.exe)?)'")) {
        $python=$Matches[1].Replace('\','/')
    } else { $python=(Get-Command python.exe -CommandType Application | Select-Object -First 1).Source }
}
if ($Modo -in ('Explorar','Mirar','Seguir','Codex','Ven','Mirada','Acompanar','Vuelo') -and !$AutorizarMovimiento) {throw 'Falta -AutorizarMovimiento'}
if ($Correr -and $Modo -ne 'Ven') {throw 'Solo Ven admite -Correr'}
if ($Autonomia -and $Modo -ne 'Codex') {throw 'Autonomia solo se admite en Codex'}
if ($AcercamientoMCP -and $Modo -ne 'Codex') {throw 'Solo Codex admite -AcercamientoMCP'}
if ($Modo -in ('Audio','Llamada','InspeccionarAudio','Tests')) {
    $localLibs=Join-Path $PSScriptRoot '.venv\checklibs'
    if (Test-Path -LiteralPath $localLibs) { $oldPath=$env:PYTHONPATH; $env:PYTHONPATH=$localLibs }
}
Push-Location -LiteralPath $PSScriptRoot
try {
    switch ($Modo) {
        Guia {
            if ($Actividad) { & $python -B continuidad.py $Actividad }
            else { & $python -B continuidad.py }
        }
        Perfil { & $python -B reflex.py --profile $Perfil.ToLowerInvariant() }
        Vuelo {
            $duration=6
            if ($PSBoundParameters.ContainsKey('Segundos')) { $duration=$Segundos }
            $extra=@()
            if ($Planear) { $extra+='--glide' }
            if ($GrabarVuelo) { $extra+='--record' }
            $level=$Altura.ToString([Globalization.CultureInfo]::InvariantCulture)
            & $python -B wings.py --arm --height $level --seconds $duration @extra
        }
        Mision {
            $duration=$Segundos
            if (-not $PSBoundParameters.ContainsKey('Segundos')) { $duration=45 }
            $extra=@()
            if ($AutorizarMovimiento) { $extra+='--arm' }
            & $python -B mission.py --goal $Objetivo.ToLowerInvariant() --seconds $duration --profile $Perfil.ToLowerInvariant() @extra
        }
        Estado { & $python -B sense.py --once }
        Referencia { & $python -B pilot.py reference }
        SimularEspalda { & $python -B escort.py --seconds $Segundos }
        Vista { & $python -B pilot.py view }
        Audio { & $python -B voice_link.py --seconds 4 }
        InspeccionarAudio { & $python -B voice_link.py --inspect }
        Ven {
            $extra=@()
            if ($Correr) { $extra+='--sprint' }
            & $python -B close_in.py --arm --smooth --align @extra
        }
        Mirada { & $python -B close_in.py --arm --gaze-only }
        Acompanar { & $python -B close_in.py --arm --repeat-walk }
        Espalda { & $python -B rear_trial.py $Segundos }
        Llamada {
            if ($HastaColgar) { & $python -B voice_link.py --connect --receive-only --until-hangup }
            else { & $python -B voice_link.py --connect --seconds $Segundos }
        }
        Explorar { & $python -B explore.py --arm --steps $Pasos }
        Observar { & $python -B accompany.py observe --seconds $Segundos }
        Mirar { & $python -B accompany.py look --seconds $Segundos --arm }
        Seguir { & $python -B accompany.py follow --seconds $Segundos --arm }
        Tests { & $python -B -m unittest test_sense test_navigation test_trials test_roam test_autonomy test_wings test_sky test_kart test_hand_prompts test_flight_replay test_happo_drive test_continuidad }
        Codex {
            $script=(Join-Path $PSScriptRoot 'cabina.py').Replace('\','/')
            $extra=@()
            $extra+=@('--profile',$Perfil.ToLowerInvariant())
            if ($Autonomia) { $extra+='--allow-autonomy' }
            if ($AcercamientoMCP) { $extra+='--allow-approach' }
            & $python -B cabina.py --grant-seconds $Segundos @extra
            if ($LASTEXITCODE -ne 0) {throw 'Sesión no habilitada'}
            $settings=@('-c',"mcp_servers.sna_trial.command='$python'",'-c',"mcp_servers.sna_trial.args=['-B','$script']")
            try { & codex.exe @settings -C $PSScriptRoot }
            finally { [IO.File]::WriteAllText((Join-Path $PSScriptRoot 'arm.local.json'),'{"until":0}') }
        }
    }
    if ($LASTEXITCODE -ne 0) { throw "Prueba detenida ($LASTEXITCODE)" }
} finally {
    if (Test-Path variable:local:oldPath) { $env:PYTHONPATH=$oldPath }
    Pop-Location
}

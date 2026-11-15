param(
    [Parameter(Mandatory = $true)][string]$PlanJson,
    [Parameter(Mandatory = $true)][string]$OutputDirectory
)

$ErrorActionPreference = 'Stop'
Add-Type -AssemblyName System.Speech

# The plan is UTF-8 without a BOM; Windows PowerShell 5.1 would otherwise read it as ANSI.
$plan = Get-Content -Raw -Encoding UTF8 -LiteralPath $PlanJson | ConvertFrom-Json
$synth = [System.Speech.Synthesis.SpeechSynthesizer]::new()
try {
    if ($plan.voice) {
        $synth.SelectVoice([string]$plan.voice)
    }
    else {
        $firstVoice = $synth.GetInstalledVoices() |
            Where-Object { $_.Enabled } |
            Select-Object -First 1
        if (-not $firstVoice) {
            throw 'No enabled Windows SAPI voice is installed.'
        }
        $synth.SelectVoice($firstVoice.VoiceInfo.Name)
    }
    $synth.Rate = [int]$plan.rate
    $voice = $synth.Voice
    [ordered]@{
        provider = 'local_windows_sapi'
        voice_name = $voice.Name
        culture = $voice.Culture.Name
        gender = [string]$voice.Gender
        age = [string]$voice.Age
    } | ConvertTo-Json | Set-Content -LiteralPath (Join-Path $OutputDirectory 'engine.json') -Encoding utf8

    foreach ($unit in $plan.units) {
        $outputPath = Join-Path $OutputDirectory ([string]$unit.filename)
        if ((Test-Path -LiteralPath $outputPath) -and -not [bool]$plan.force) {
            continue
        }
        $synth.SetOutputToWaveFile($outputPath)
        $synth.Speak([string]$unit.spoken_text)
        $synth.SetOutputToNull()
    }
}
finally {
    $synth.Dispose()
}

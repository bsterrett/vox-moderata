$ErrorActionPreference = 'Stop'
# The Python caller decodes stdout as UTF-8 under both Windows PowerShell and PowerShell 7.
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8
Add-Type -AssemblyName System.Speech

$synth = [System.Speech.Synthesis.SpeechSynthesizer]::new()
try {
    $voices = @(
        $synth.GetInstalledVoices() |
            Where-Object { $_.Enabled } |
            ForEach-Object {
                [ordered]@{
                    name = $_.VoiceInfo.Name
                    culture = $_.VoiceInfo.Culture.Name
                    gender = [string]$_.VoiceInfo.Gender
                    age = [string]$_.VoiceInfo.Age
                }
            }
    )
    ConvertTo-Json -InputObject $voices -Compress
}
finally {
    $synth.Dispose()
}

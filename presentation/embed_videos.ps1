# Swaps each VIDEO_<scene> poster for the embedded MP4 (plays on slide entry), saves the final deck,
# and exports every slide as a PNG for review. Leaves any PowerPoint files you already have open alone.
param(
    [string]$In = "deck_base.pptx",
    [string]$Out = "Traffic_Signal_Optimization_Agent.pptx",
    [string]$PngDir = "qa"
)
$root = $PSScriptRoot
$inPath = Join-Path $root $In
$outPath = Join-Path $root $Out
$pngPath = Join-Path $root $PngDir

$pp = New-Object -ComObject PowerPoint.Application
$alreadyOpen = $pp.Presentations.Count
try {
    # Open(FileName, ReadOnly, Untitled, WithWindow)
    $pres = $pp.Presentations.Open($inPath, 0, 0, 0)
    foreach ($slide in $pres.Slides) {
        $posters = @($slide.Shapes | Where-Object { $_.Name -like "VIDEO_*" })
        foreach ($p in $posters) {
            $scene = $p.Name.Substring(6)
            $video = Join-Path $root "videos\$scene.mp4"
            $poster = Join-Path $root "assets\poster_$scene.png"
            # AddMediaObject2(FileName, LinkToFile, SaveWithDocument, Left, Top, Width, Height)
            $m = $slide.Shapes.AddMediaObject2($video, 0, -1, $p.Left, $p.Top, $p.Width, $p.Height)
            $m.Name = "Animation $scene"
            $m.AlternativeText = $p.AlternativeText
            $m.MediaFormat.SetDisplayPictureFromFile($poster)
            $m.AnimationSettings.PlaySettings.PlayOnEntry = -1
            $m.AnimationSettings.PlaySettings.HideWhileNotPlaying = 0
            $p.Delete()
            "slide $($slide.SlideIndex): embedded $scene"
        }
    }
    $pres.SaveAs($outPath, 24)  # ppSaveAsOpenXMLPresentation
    if (-not (Test-Path $pngPath)) { New-Item -ItemType Directory $pngPath | Out-Null }
    Get-ChildItem $pngPath -Filter "slide-*.png" | Remove-Item
    foreach ($slide in $pres.Slides) {
        $slide.Export((Join-Path $pngPath ("slide-{0:D2}.png" -f $slide.SlideIndex)), "PNG", 1600, 900)
    }
    $pres.Close()
    "saved $outPath"
} finally {
    if ($alreadyOpen -eq 0) { $pp.Quit() }
}

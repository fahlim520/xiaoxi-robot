param([string]$FileName="draft.pptx",[string]$OutDir="check",[switch]$Pdf)
$ErrorActionPreference="Stop"
$folder=New-Item -ItemType Directory -Path $OutDir -Force
$doc=(Get-Item -LiteralPath $FileName).FullName
$app=New-Object -ComObject PowerPoint.Application
$open=$null
try {
  $open=$app.Presentations.Open($doc,-1,0,0)
  $w = $open.PageSetup.SlideWidth
  $h = $open.PageSetup.SlideHeight
  $spots = @()
  foreach($slide in $open.Slides) {
    $idx=$slide.SlideIndex
    $slide.Export((Join-Path $folder.FullName "s$idx.png"),'PNG',1280,720)
    foreach($sh in $slide.Shapes) {
      if($sh.HasTextFrame -and $sh.TextFrame.HasText) {
        $r=$sh.TextFrame.TextRange
        $spots += [pscustomobject]@{page=$idx;label=$sh.Name; body=$r.Text; x=$r.BoundLeft; y=$r.BoundTop; width=$r.BoundWidth; height=$r.BoundHeight; font=$r.Font.Name;pt=$r.Font.Size;east=$r.Font.NameFarEast}
        if(($r.BoundLeft -lt -1) -or ($r.BoundTop -lt -1) -or ($r.BoundLeft+$r.BoundWidth -gt $w+1) -or ($r.BoundTop+$r.BoundHeight -gt $h+1) -or ($r.BoundWidth -gt $sh.Width+2) -or ($r.BoundHeight -gt $sh.Height+2)) {Write-Output "Review $idx $($sh.Name) $($r.Text)"}
      }
    }
  }
  $spots | ConvertTo-Json -Depth 3 | Set-Content -LiteralPath (Join-Path $folder.FullName 'bounds.json') -Encoding UTF8
  if ($Pdf) {$open.SaveAs((Join-Path $folder.FullName "slides.pdf"),32)}
  Write-Output "PowerPoint render $($open.Slides.Count) slides"
} finally {
 if ($open) {$open.Close()}
 [void][Runtime.InteropServices.Marshal]::ReleaseComObject($app)
}

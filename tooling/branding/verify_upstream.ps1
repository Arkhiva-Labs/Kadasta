param([Parameter(Mandatory)][string]$Binary)
$ErrorActionPreference = 'Stop'
$signature = Get-AuthenticodeSignature -LiteralPath $Binary
if ($signature.Status -ne 'Valid' -or $signature.SignerCertificate.Subject -notmatch 'CN=Mozilla Corporation(?:,|$)') {
    throw 'The upstream input does not have a valid Mozilla Corporation signature.'
}
@{status = $signature.Status.ToString(); signer = $signature.SignerCertificate.Subject} | ConvertTo-Json -Compress

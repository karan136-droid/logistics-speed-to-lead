/**
 * Email relay for leadflow (EMAIL_TRANSPORT=apps_script).
 *
 * Deploy from the Google account that should send the emails:
 *   1. script.google.com -> New project -> paste this file.
 *   2. Project Settings -> Script properties -> add RELAY_SECRET = a long
 *      random string (the same value goes in the server's EMAIL_RELAY_SECRET).
 *   3. Deploy -> New deployment -> Web app; Execute as: Me; Who has access:
 *      Anyone. Authorise when asked. Copy the /exec URL into EMAIL_RELAY_URL.
 *
 * The secret stops anyone else using the URL to send mail. Only plain-text
 * emails are sent; quota is MailApp's daily limit for the account.
 */
function doPost(e) {
  var out = function (obj) {
    return ContentService.createTextOutput(JSON.stringify(obj)).setMimeType(ContentService.MimeType.JSON);
  };
  try {
    var req = JSON.parse(e.postData.contents);
    var secret = PropertiesService.getScriptProperties().getProperty('RELAY_SECRET');
    if (!secret || req.secret !== secret) return out({ ok: false, error: 'unauthorised' });
    if (!req.to || !req.subject || !req.body) return out({ ok: false, error: 'to, subject and body are required' });
    var options = { name: 'Logistics enquiries' };
    if (req.replyTo) options.replyTo = req.replyTo;
    MailApp.sendEmail(req.to, String(req.subject).slice(0, 250), String(req.body), options);
    return out({ ok: true, remaining_quota: MailApp.getRemainingDailyQuota() });
  } catch (err) {
    return out({ ok: false, error: String(err).slice(0, 300) });
  }
}

function doGet() {
  return ContentService.createTextOutput(JSON.stringify({ ok: true, service: 'leadflow-mailer' }))
    .setMimeType(ContentService.MimeType.JSON);
}

import json
import boto3
import os
import re
import smtplib
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText
from datetime import datetime
import uuid
import requests
import unicodedata
import html

# AWS and env setup
s3_client = boto3.client('s3')
BUCKET_NAME = os.environ.get('BUCKET_NAME')
SENDER = os.environ.get('SENDER')
RECEIVER = os.environ.get('RECEIVER')
GMAIL_PASSWORD = os.environ.get('GMAIL_PASSWORD')
FRONTEND_BASE_URL = os.environ.get('FRONTEND_BASE_URL')
PRESIGNED_EXPIRATION = int(os.environ.get('PRESIGNED_EXPIRATION', 7*24*60*60))
RECAPTCHA_SECRET_KEY = os.environ.get('RECAPTCHA_SECRET_KEY')

# Upload types we accept, and the extension to store when the file name has an unexpected one
ALLOWED_TYPES = {
    "application/pdf": ".pdf",
    "image/png": ".png",
    "image/jpeg": ".jpg",
    "image/jpg": ".jpg",
}
ALLOWED_EXTENSIONS = {".pdf", ".png", ".jpg", ".jpeg"}
REQUIRED_FIELDS = ("firstName", "lastName", "company", "email", "phone", "quantity", "size")
EMAIL_PATTERN = re.compile(r"[^\s@]+@[^\s@]+\.[^\s@]+")
MAX_FIELD_LENGTH = 200
HONEYPOT_FIELD = "extraNotes"  # hidden in the form; only bots fill it in

# Brand colors
colors = {
    "dark_blue": "#161925",
    "red": "#b9272c",
    "blue": "#235789",
    "yellow": "#f4c430",
    "white": "#fdfffc"
}


def send_email(file_name, file_key, first_name, last_name, company, email, phone, quantity, size):
    """Send an HTML email with Download and View buttons + user info"""
    download_link = f"{FRONTEND_BASE_URL}{file_key}?action=download"
    view_link = f"{FRONTEND_BASE_URL}{file_key}?action=view"
    subject_company = " ".join(str(company or "").split())  # no line breaks in the header
    subject = f"New File Uploaded - {subject_company}" if subject_company else "New File Uploaded"
    # Escape customer-entered values before inserting them into the HTML body
    file_name, first_name, last_name, company, email, phone, quantity, size = (
        html.escape(str(v or "")) for v in (file_name, first_name, last_name, company, email, phone, quantity, size)
    )

    html_body = f"""
    <html>
      <body style="background-color:{colors['dark_blue']}; color:{colors['white']}; font-family: Arial, sans-serif; padding: 20px;">
        <h2 style="color:{colors['white']};">📤 New File Uploaded</h2>
        <p style="color:{colors['white']};">A new file has been uploaded. You can view it in your browser or download it directly:</p>
        
        <div style="margin-top: 10px;">
          <a href="{download_link}" 
             download="{file_name}"
             style="
                 display: inline-block;
                 padding: 12px 20px;
                 margin-right: 10px;
                 background-color:{colors['red']};
                 color:{colors['white']};
                 text-decoration: none;
                 border-radius: 5px;
                 font-weight: bold;">
             ⬇️ Download {file_name}
          </a>
          
          <a href="{view_link}" 
             target="_blank"
             style="
                 display: inline-block;
                 padding: 12px 20px;
                 background-color:{colors['blue']};
                 color:{colors['white']};
                 text-decoration: none;
                 border-radius: 5px;
                 font-weight: bold;">
             🖼️ View {file_name}
          </a>
        </div>

        <hr style="margin: 30px 0; border-color: {colors['white']};" />

        <h3 style="color:{colors['yellow']};">Uploader Information</h3>
        <ul style="list-style: none; padding: 0;">
          <li><strong style="color:{colors['white']};">First Name:</strong> {first_name}</li>
          <li><strong style="color:{colors['white']};">Last Name:</strong> {last_name}</li>
          <li><strong style="color:{colors['white']};">Company:</strong> {company}</li>
          <li><strong style="color:{colors['white']};">Email:</strong> {email}</li>
          <li><strong style="color:{colors['white']};">Phone:</strong> {phone}</li>
        </ul>

        <h3 style="color:{colors['yellow']};">Order Specs</h3>
        <ul style="list-style: none; padding: 0;">
          <li><strong style="color:{colors['white']};">Quantity:</strong> {quantity}</li>
          <li><strong style="color:{colors['white']};">Final Size:</strong> {size}</li>
        </ul>
      </body>
    </html>
    """

    msg = MIMEMultipart("alternative")
    msg["From"] = SENDER
    msg["To"] = RECEIVER
    msg["Subject"] = subject
    msg.attach(MIMEText(html_body, "html"))

    try:
        with smtplib.SMTP_SSL("smtp.gmail.com", 465) as server:
            server.login(SENDER, GMAIL_PASSWORD)
            server.send_message(msg)
        print("✅ Email sent successfully!")
    except Exception as e:
        print("❌ Error sending email:", e)


def verify_recaptcha(token: str) -> bool:
    """Verify reCAPTCHA token with Google's API. Returns False on any failure."""
    if not token:
        print("No reCAPTCHA token provided.")
        return False

    url = "https://www.google.com/recaptcha/api/siteverify"
    payload = {
        'secret': RECAPTCHA_SECRET_KEY,
        'response': token
    }

    try:
        response = requests.post(url, data=payload, timeout=5)  # must stay below the function's own 10s timeout
        result = response.json()
        print("reCAPTCHA verification response:", result)
        return result.get("success", False)
    except requests.Timeout:
        print("❌ reCAPTCHA verification timed out")
        return False
    except Exception as e:
        print("❌ Error verifying reCAPTCHA:", e)
        return False


def reject(status, code, message):
    """Refuse a request. The upload form retries a 403 once with a new token, and never retries a 400."""
    print(f"❌ Rejected ({code}): {message}")
    return {"statusCode": status, "body": json.dumps({"code": code, "message": message})}


def lambda_handler(event, context):
    print("Event received:", json.dumps(event))

    body = {}
    if "body" in event:
        try:
            body = json.loads(event.get("body") or "{}")
        except json.JSONDecodeError:
            print("❌ Failed to parse body as JSON")
            return {"statusCode": 400, "body": json.dumps({"message": "Invalid JSON body"})}
    else:
        body = event

    if not isinstance(body, dict):
        return reject(400, "invalid_request", "Invalid JSON body")

    action = body.get("action", "upload")

    if action == "upload":
        # --- Upload workflow ---
        if body.get(HONEYPOT_FIELD):
            return reject(400, "invalid_request", "Invalid submission")

        file_name = str(body.get("fileName") or "").strip()
        file_type = str(body.get("fileType") or "")
        fields = {name: str(body.get(name) or "").strip()[:MAX_FIELD_LENGTH] for name in REQUIRED_FIELDS}

        if not file_name:
            return reject(400, "invalid_request", "fileName is required")
        if file_type not in ALLOWED_TYPES:
            return reject(400, "invalid_request", "Unsupported file type")
        missing = [name for name, value in fields.items() if not value]
        if missing:
            return reject(400, "invalid_request", f"Missing required fields: {', '.join(missing)}")
        if not EMAIL_PATTERN.fullmatch(fields["email"]):
            return reject(400, "invalid_request", "Invalid email address")

        # Last, because it calls Google and uses up the visitor's single-use token
        if not verify_recaptcha(body.get("recaptchaToken", "")):
            return reject(403, "captcha_failed", "reCAPTCHA verification failed")

        # Generate unique file key
        ext = os.path.splitext(file_name)[1].lower()
        if ext not in ALLOWED_EXTENSIONS:
            ext = ALLOWED_TYPES[file_type]
        unique_name = f"{datetime.utcnow().strftime('%Y%m%dT%H%M%S')}_{uuid.uuid4().hex}{ext}"

        # Presigned PUT URL for frontend upload
        try:
            put_url = s3_client.generate_presigned_url(
                'put_object',
                Params={'Bucket': BUCKET_NAME, 'Key': unique_name, 'ContentType': file_type},
                ExpiresIn=900  # short-lived PUT URL
            )
        except Exception as e:
            print("❌ PUT URL error:", e)
            put_url = None

        # Send email to owner with frontend links (no presigned URL in email)
        send_email(
            file_name[:MAX_FIELD_LENGTH], unique_name, fields["firstName"], fields["lastName"], fields["company"],
            fields["email"], fields["phone"], fields["quantity"], fields["size"]
        )

        return {
            "statusCode": 200,
            "body": json.dumps({
                "uploadUrl": put_url,
                "fileKey": unique_name
            })
        }

    elif action == "generate_link":
        # --- Generate presigned URL workflow ---
        file_key = body.get("fileKey")
        link_type = body.get("type")  # "download" or "view"

        if not file_key or link_type not in ["download", "view"]:
            return {"statusCode": 400, "body": json.dumps({"message": "fileKey and valid type are required"})}

        params = {'Bucket': BUCKET_NAME, 'Key': file_key}
        if link_type == "download":
            # Set download filename for attachment
            safe_file_name = unicodedata.normalize('NFKD', file_key).encode('ascii', 'ignore').decode('ascii')
            params['ResponseContentDisposition'] = f'attachment; filename="{safe_file_name}"'

        try:
            url = s3_client.generate_presigned_url(
                'get_object',
                Params=params,
                ExpiresIn=PRESIGNED_EXPIRATION
            )
        except Exception as e:
            print("❌ Presigned URL error:", e)
            return {"statusCode": 500, "body": json.dumps({"message": "Failed to generate URL"})}

        return {"statusCode": 200, "body": json.dumps({"url": url})}

    else:
        return {"statusCode": 400, "body": json.dumps({"message": "Invalid action"})}




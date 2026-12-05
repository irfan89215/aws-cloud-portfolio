import hashlib
import hmac
import json
import os
import time

import boto3
from botocore.exceptions import ClientError

dynamodb = boto3.resource("dynamodb")
table = dynamodb.Table(os.environ.get("TABLE_NAME", "visitor-counter"))

# Secret used to hash visitor IP addresses. Set it as a Lambda environment variable.
# The function refuses to start without it, so raw or weakly hashed IPs are never stored.
SALT = os.environ["HASH_SALT"]
WINDOW_DAYS = int(os.environ.get("UNIQUE_WINDOW_DAYS", "30"))


def visitor_key(event):
    """Return a salted hash of the caller's IP address. The IP itself is never stored."""
    ip = event.get("requestContext", {}).get("http", {}).get("sourceIp", "unknown")
    digest = hmac.new(SALT.encode(), ip.encode(), hashlib.sha256).hexdigest()
    return "visitor#" + digest[:32]


def is_new_visitor(key, now):
    """Record the visitor for the counting window. True only the first time in that window."""
    try:
        table.put_item(
            Item={"id": key, "expires_at": now + WINDOW_DAYS * 86400},
            # Also counts as new if an old entry has expired but DynamoDB has not deleted it yet.
            ConditionExpression="attribute_not_exists(#id) OR #exp < :now",
            ExpressionAttributeNames={"#id": "id", "#exp": "expires_at"},
            ExpressionAttributeValues={":now": now},
        )
        return True
    except ClientError as error:
        if error.response["Error"]["Code"] == "ConditionalCheckFailedException":
            return False
        raise


def lambda_handler(event, context):
    now = int(time.time())
    new_visitor = is_new_visitor(visitor_key(event), now)

    # One atomic update: every call is a page view, and a new visitor also adds one unique visitor.
    response = table.update_item(
        Key={"id": "site"},
        UpdateExpression="ADD visits :one, unique_visitors :u",
        ExpressionAttributeValues={":one": 1, ":u": 1 if new_visitor else 0},
        ReturnValues="UPDATED_NEW",
    )
    attributes = response["Attributes"]
    return {
        "statusCode": 200,
        "headers": {"Content-Type": "application/json"},
        "body": json.dumps(
            {
                "count": int(attributes["visits"]),
                "unique": int(attributes["unique_visitors"]),
            }
        ),
    }

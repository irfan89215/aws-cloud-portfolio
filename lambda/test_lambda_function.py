"""Unit tests for the visitor counter Lambda function.

boto3 is patched, so no AWS account, credentials, or network are needed.
"""
import json
import os
import sys
import time
from decimal import Decimal
from unittest.mock import MagicMock, patch

import pytest
from botocore.exceptions import ClientError

os.environ["HASH_SALT"] = "test-salt"  # must be set before the function is imported

IP = "203.0.113.7"


def event_from(ip=IP):
    return {"requestContext": {"http": {"sourceIp": ip}}}


def conditional_failure():
    return ClientError(
        {"Error": {"Code": "ConditionalCheckFailedException", "Message": "exists"}},
        "PutItem",
    )


def make_table(views=5, unique=2):
    table = MagicMock()
    # DynamoDB returns numbers as Decimal
    table.update_item.return_value = {
        "Attributes": {"visits": Decimal(views), "unique_visitors": Decimal(unique)}
    }
    return table


def load_function(table):
    """Import lambda_function with a fake DynamoDB table in place of the real one."""
    fake_resource = MagicMock()
    fake_resource.Table.return_value = table
    sys.modules.pop("lambda_function", None)
    with patch("boto3.resource", return_value=fake_resource):
        import lambda_function
    return lambda_function


def test_returns_200_with_page_views_and_unique_visitors():
    module = load_function(make_table(views=12, unique=4))

    response = module.lambda_handler(event_from(), None)

    assert response["statusCode"] == 200
    assert response["headers"]["Content-Type"] == "application/json"
    assert json.loads(response["body"]) == {"count": 12, "unique": 4}


def test_new_visitor_adds_one_unique_visitor():
    table = make_table()
    module = load_function(table)

    module.lambda_handler(event_from(), None)

    table.put_item.assert_called_once()
    assert table.update_item.call_args.kwargs["ExpressionAttributeValues"][":u"] == 1


def test_returning_visitor_is_not_counted_again():
    table = make_table()
    table.put_item.side_effect = conditional_failure()
    module = load_function(table)

    response = module.lambda_handler(event_from(), None)

    assert table.update_item.call_args.kwargs["ExpressionAttributeValues"][":u"] == 0
    assert response["statusCode"] == 200  # still counted as a page view


def test_every_call_is_one_atomic_page_view_update():
    table = make_table()
    module = load_function(table)

    module.lambda_handler(event_from(), None)

    table.update_item.assert_called_once()
    kwargs = table.update_item.call_args.kwargs
    assert kwargs["Key"] == {"id": "site"}
    assert kwargs["UpdateExpression"] == "ADD visits :one, unique_visitors :u"
    assert kwargs["ExpressionAttributeValues"][":one"] == 1


def test_raw_ip_address_is_never_stored():
    table = make_table()
    module = load_function(table)

    module.lambda_handler(event_from(IP), None)

    stored_id = table.put_item.call_args.kwargs["Item"]["id"]
    assert stored_id.startswith("visitor#")
    assert IP not in str(table.mock_calls)


def test_same_ip_gives_same_key_and_different_ips_differ():
    table = make_table()
    module = load_function(table)

    module.lambda_handler(event_from("203.0.113.7"), None)
    module.lambda_handler(event_from("203.0.113.7"), None)
    module.lambda_handler(event_from("198.51.100.9"), None)

    keys = [c.kwargs["Item"]["id"] for c in table.put_item.call_args_list]
    assert keys[0] == keys[1]
    assert keys[0] != keys[2]


def test_stored_visitor_entry_expires_after_the_window():
    table = make_table()
    module = load_function(table)

    module.lambda_handler(event_from(), None)

    expires_at = table.put_item.call_args.kwargs["Item"]["expires_at"]
    days = (expires_at - time.time()) / 86400
    assert 29.9 < days < 30.1


def test_request_without_source_ip_still_works():
    module = load_function(make_table())

    assert module.lambda_handler({}, None)["statusCode"] == 200


def test_uses_the_visitor_counter_table():
    os.environ.pop("TABLE_NAME", None)
    fake_resource = MagicMock()
    fake_resource.Table.return_value = make_table()
    sys.modules.pop("lambda_function", None)
    with patch("boto3.resource", return_value=fake_resource):
        import lambda_function  # noqa: F401

    fake_resource.Table.assert_called_once_with("visitor-counter")


def test_unexpected_visitor_check_errors_are_not_swallowed():
    table = make_table()
    table.put_item.side_effect = ClientError(
        {"Error": {"Code": "ProvisionedThroughputExceededException", "Message": "slow down"}},
        "PutItem",
    )
    module = load_function(table)

    with pytest.raises(ClientError):
        module.lambda_handler(event_from(), None)


def test_database_errors_are_not_swallowed():
    """An unhandled error must reach Lambda so the Errors metric and alarm fire."""
    table = make_table()
    table.update_item.side_effect = RuntimeError("DynamoDB unavailable")
    module = load_function(table)

    with pytest.raises(RuntimeError):
        module.lambda_handler(event_from(), None)

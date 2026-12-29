from tidewater_toolkit.apply import error_code, make_call, method_name, run_calls
from tidewater_toolkit.plan import Call


class Err(Exception):
    def __init__(self, code):
        self.response = {"Error": {"Code": code}}


class Client:
    """Fails each operation with the codes queued for it, then succeeds."""

    def __init__(self, fail=None):
        self.fail = {k: list(v) for k, v in (fail or {}).items()}
        self.made = []

    def __getattr__(self, name):
        def call(**params):
            queued = self.fail.get(name)
            if queued:
                raise Err(queued.pop(0))
            self.made.append((name, params))
            return {}
        return call


def c(op, **params):
    return Call(op, params, "why", "s3")


def test_method_name_and_error_code():
    assert method_name("PutBucketLifecycleConfiguration") == "put_bucket_lifecycle_configuration"
    for operation, name in (("ModifyDBInstance", "modify_db_instance"), ("CopyDBClusterSnapshot", "copy_db_cluster_snapshot"),
                            ("ModifyDbInstance", "modify_db_instance"), ("GetEC2InstanceRecommendations", "get_ec2_instance_recommendations"),
                            ("GetClusterCredentialsWithIAM", "get_cluster_credentials_with_iam"), ("ListObjectsV2", "list_objects_v2"),
                            ("ListWebACLs", "list_web_acls"), ("StartOTelEnrichment", "start_otel_enrichment")):
        assert method_name(operation) == name
    assert error_code(Err("NoSuchBucket")) == "NoSuchBucket"
    assert error_code(ValueError("x")) == "ValueError"


def test_runs_in_order_and_records_each():
    client, seen = Client(), []
    run = run_calls([c("CreateBucket", Bucket="b"), c("PutBucketTagging", Bucket="b")], lambda _: client,
                    on_call=seen.append)
    assert run.ok and [m for m, _ in client.made] == ["create_bucket", "put_bucket_tagging"]
    assert seen == run.entries == [{"operation": "CreateBucket", "ok": True}, {"operation": "PutBucketTagging", "ok": True}]


def test_stops_at_first_failure():
    client = Client({"put_bucket_tagging": ["AccessDenied"]})
    run = run_calls([c("PutBucketTagging"), c("PutBucketPolicy")], lambda _: client)
    assert not run.ok and run.failed == "PutBucketTagging" and run.code == "AccessDenied"
    assert run.entries == [{"operation": "PutBucketTagging", "ok": False, "error": "AccessDenied"}]
    assert client.made == []


def test_retries_only_what_the_tool_names():
    waits = []
    client = Client({"put_bucket_tagging": ["NoSuchBucket", "NoSuchBucket"]})
    code = make_call(client, c("PutBucketTagging"), sleep=waits.append, retry=lambda call, code: code == "NoSuchBucket")
    assert code is None and len(waits) == 2
    client = Client({"put_bucket_tagging": ["NoSuchBucket"]})
    assert make_call(client, c("PutBucketTagging"), sleep=waits.append) == "NoSuchBucket"


def test_skip_marks_calls_already_done():
    client = Client()
    run = run_calls([c("CreateBucket"), c("PutBucketTagging")], lambda _: client,
                    skip=lambda call: call.operation == "CreateBucket")
    assert run.entries[0] == {"operation": "CreateBucket", "ok": True, "skipped": True}
    assert [m for m, _ in client.made] == ["put_bucket_tagging"]

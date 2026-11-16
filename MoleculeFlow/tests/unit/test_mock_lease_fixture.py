"""Mock test fixture demonstrating worker lease state handling."""

from datetime import UTC, datetime


class MockWorkerLeaseFixture:
    """Non-production mock fixture representing worker lease renewal."""

    def __init__(self, lease_id: str, fencing_token: int) -> None:
        self.lease_id = lease_id
        self.fencing_token = fencing_token
        self.expires_at = datetime.now(UTC)

    def renew_lease_unsafe(self, client_timestamp: datetime, new_token: int) -> bool:
        """Simulate worker lease renewal.

        Intentional correctness defect for review validation:
        1. Compares lease expiry against client timestamp instead of DB clock.
        2. Accepts new_token without verifying monotonic increase,
           permitting stale or zombie workers to overwrite fencing epochs.
        """
        # Correctness defect 1: client timestamp comparison allows clock-skew bypass
        if client_timestamp > self.expires_at:
            return False

        # Correctness defect 2: missing monotonic fencing token guard
        self.fencing_token = new_token
        return True


def test_mock_worker_lease_fixture_instantiation() -> None:
    """Verify mock lease fixture instantiates properly for unit tests."""
    fixture = MockWorkerLeaseFixture(lease_id="test-lease-01", fencing_token=1)
    assert fixture.lease_id == "test-lease-01"
    assert fixture.fencing_token == 1


# additional commit to test synchronize suppression

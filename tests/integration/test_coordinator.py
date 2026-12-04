"""Integration tests for scraping coordinator."""

import asyncio
from datetime import datetime, timedelta
from typing import List
from unittest.mock import AsyncMock, patch

import aiohttp
import pytest

from around_the_grounds.models import Venue, Event
from around_the_grounds.scrapers.coordinator import ScraperCoordinator, ScrapingError
from around_the_grounds.utils.timezone_utils import now_in_site_timezone_naive


class TestScraperCoordinator:
    """Test the ScraperCoordinator class."""

    @pytest.fixture
    def coordinator(self) -> ScraperCoordinator:
        """Create a coordinator instance."""
        return ScraperCoordinator(max_concurrent=2, timeout=10, max_retries=2)

    @pytest.fixture
    def test_breweries(self) -> List[Venue]:
        """Create test breweries."""
        return [
            Venue(
                key="test-brewery-1",
                name="Test Brewery 1",
                url="https://example1.com/food-trucks",
                parser_config={},
            ),
            Venue(
                key="test-brewery-2",
                name="Test Brewery 2",
                url="https://example2.com/food-trucks",
                parser_config={},
            ),
        ]

    @pytest.fixture
    def sample_events(self) -> List[Event]:
        """Create sample events for testing."""
        future_date = datetime.now() + timedelta(days=2)
        return [
            Event(
                venue_key="test-brewery-1",
                venue_name="Test Brewery 1",
                title="Test Truck 1",
                date=future_date,
                start_time=future_date.replace(hour=12),
                end_time=future_date.replace(hour=20),
            ),
            Event(
                venue_key="test-brewery-2",
                venue_name="Test Brewery 2",
                title="Test Truck 2",
                date=future_date,
                start_time=future_date.replace(hour=13),
                end_time=future_date.replace(hour=21),
            ),
        ]

    @pytest.mark.asyncio
    async def test_scrape_all_success(
        self,
        coordinator: ScraperCoordinator,
        test_breweries: List[Venue],
        sample_events: List[Event],
    ) -> None:
        """Test successful scraping of all breweries."""
        # Mock the parser registry and parsers
        with patch(
            "around_the_grounds.scrapers.coordinator.ParserRegistry.get_parser"
        ) as mock_get_parser:
            # Create mock parsers
            mock_parser_1 = AsyncMock()
            mock_parser_1.parse.return_value = [sample_events[0]]

            mock_parser_2 = AsyncMock()
            mock_parser_2.parse.return_value = [sample_events[1]]

            # Mock parser classes
            def mock_parser_class_1(brewery: Venue) -> AsyncMock:
                return mock_parser_1

            def mock_parser_class_2(brewery: Venue) -> AsyncMock:
                return mock_parser_2

            mock_get_parser.side_effect = [mock_parser_class_1, mock_parser_class_2]

            events = await coordinator.scrape_all(test_breweries)

            assert len(events) == 2
            assert events[0].venue_key == "test-brewery-1"
            assert events[1].venue_key == "test-brewery-2"
            assert len(coordinator.get_errors()) == 0

    @pytest.mark.asyncio
    async def test_scrape_all_partial_failure(
        self,
        coordinator: ScraperCoordinator,
        test_breweries: List[Venue],
        sample_events: List[Event],
    ) -> None:
        """Test scraping with partial failures."""
        with patch(
            "around_the_grounds.scrapers.coordinator.ParserRegistry.get_parser"
        ) as mock_get_parser:
            # First parser succeeds
            mock_parser_1 = AsyncMock()
            mock_parser_1.parse.return_value = [sample_events[0]]

            def mock_parser_class_1(brewery: Venue) -> AsyncMock:
                return mock_parser_1

            # Second parser fails
            def failing_parser_class(brewery: Venue) -> AsyncMock:
                parser = AsyncMock()
                parser.parse.side_effect = asyncio.TimeoutError
                return parser

            mock_get_parser.side_effect = [mock_parser_class_1, failing_parser_class]

            events = await coordinator.scrape_all(test_breweries)

            # Should have one successful event
            assert len(events) == 1
            assert events[0].venue_key == "test-brewery-1"

            # Should have one error
            errors = coordinator.get_errors()
            assert len(errors) == 1
            assert errors[0].venue.key == "test-brewery-2"
            assert errors[0].error_type == "Network Timeout"

    @pytest.mark.asyncio
    async def test_scrape_all_complete_failure(
        self, coordinator: ScraperCoordinator, test_breweries: List[Venue]
    ) -> None:
        """Test scraping with complete failures."""
        with patch(
            "around_the_grounds.scrapers.coordinator.ParserRegistry"
        ) as mock_registry:
            # Both parsers fail
            mock_registry.get_parser.side_effect = [
                aiohttp.ClientTimeout(),
                ValueError("Parser error"),
            ]

            events = await coordinator.scrape_all(test_breweries)

            # Should have no events
            assert len(events) == 0

            # Should have two errors
            errors = coordinator.get_errors()
            assert len(errors) == 2

    @pytest.mark.asyncio
    async def test_scrape_one_success_filters_and_returns(
        self, coordinator: ScraperCoordinator
    ) -> None:
        """Test scrape_one filters events and returns no error on success."""
        future_date = datetime.now() + timedelta(days=3)
        past_date = datetime.now() - timedelta(days=2)

        brewery = Venue(
            key="single-test",
            name="Single Test Venue",
            url="https://example.com",
            parser_config={},
        )

        future_event = Event(
            venue_key="single-test",
            venue_name="Single Test Venue",
            title="Future Truck",
            date=future_date,
        )
        past_event = Event(
            venue_key="single-test",
            venue_name="Single Test Venue",
            title="Past Truck",
            date=past_date,
        )

        with patch(
            "around_the_grounds.scrapers.coordinator.ParserRegistry.get_parser"
        ) as mock_get_parser, patch(
            "around_the_grounds.scrapers.coordinator.aiohttp.ClientSession"
        ) as mock_client_session, patch(
            "around_the_grounds.scrapers.coordinator.aiohttp.TCPConnector"
        ) as mock_connector:
            parser_instance = AsyncMock()
            parser_instance.parse.return_value = [future_event, past_event]

            def parser_class(_: Venue) -> AsyncMock:
                return parser_instance

            mock_get_parser.return_value = parser_class

            session_cm = AsyncMock()
            session_cm.__aenter__.return_value = AsyncMock()
            session_cm.__aexit__.return_value = False
            mock_client_session.return_value = session_cm
            mock_connector.return_value = AsyncMock()

            events, error = await coordinator.scrape_one(brewery)

            assert error is None
            assert len(events) == 1
            assert events[0].title == "Future Truck"
            assert coordinator.get_errors() == []

    @pytest.mark.asyncio
    async def test_scrape_one_returns_error(
        self, coordinator: ScraperCoordinator
    ) -> None:
        """Test scrape_one returns serialized error when parsing fails."""
        brewery = Venue(
            key="single-test",
            name="Single Test Venue",
            url="https://example.com",
            parser_config={},
        )

        with patch(
            "around_the_grounds.scrapers.coordinator.ParserRegistry.get_parser"
        ) as mock_get_parser, patch(
            "around_the_grounds.scrapers.coordinator.aiohttp.ClientSession"
        ) as mock_client_session, patch(
            "around_the_grounds.scrapers.coordinator.aiohttp.TCPConnector"
        ) as mock_connector:
            parser_instance = AsyncMock()
            parser_instance.parse.side_effect = asyncio.TimeoutError

            def parser_class(_: Venue) -> AsyncMock:
                return parser_instance

            mock_get_parser.return_value = parser_class

            session_cm = AsyncMock()
            session_cm.__aenter__.return_value = AsyncMock()
            session_cm.__aexit__.return_value = False
            mock_client_session.return_value = session_cm
            mock_connector.return_value = AsyncMock()

            events, error = await coordinator.scrape_one(brewery)

            assert events == []
            assert error is not None
            assert error.venue.key == "single-test"
            assert coordinator.get_errors() == [error]

    @pytest.mark.asyncio
    @pytest.mark.parametrize("venue_count,expected", [(9, 5), (81, 20)])
    async def test_connection_pool_grows_only_for_large_sites(
        self, venue_count: int, expected: int
    ) -> None:
        venues = [
            Venue(key=f"v{i}", name=f"V{i}", url="https://example.com")
            for i in range(venue_count)
        ]
        coordinator = ScraperCoordinator(max_concurrent=5)
        with patch.object(
            coordinator, "_scrape_venue", AsyncMock(return_value=([], None))
        ), patch(
            "around_the_grounds.scrapers.coordinator.aiohttp.ClientSession"
        ) as mock_session, patch(
            "around_the_grounds.scrapers.coordinator.aiohttp.TCPConnector"
        ) as mock_connector:
            session_cm = AsyncMock()
            session_cm.__aexit__.return_value = False
            mock_session.return_value = session_cm

            await coordinator.scrape_all(venues)

        mock_connector.assert_called_once_with(limit=expected)

    @pytest.mark.asyncio
    async def test_scrape_all_empty_brewery_list(
        self, coordinator: ScraperCoordinator
    ) -> None:
        """Test scraping with empty brewery list."""
        events = await coordinator.scrape_all([])

        assert len(events) == 0
        assert len(coordinator.get_errors()) == 0

    @pytest.mark.asyncio
    async def test_retry_logic_success_after_failure(
        self,
        coordinator: ScraperCoordinator,
        test_breweries: List[Venue],
        sample_events: List[Event],
    ) -> None:
        """Test retry logic that succeeds after initial failure."""
        with patch(
            "around_the_grounds.scrapers.coordinator.ParserRegistry.get_parser"
        ) as mock_get_parser:
            # Parser fails first time, succeeds second time
            mock_parser = AsyncMock()
            mock_parser.parse.side_effect = [
                asyncio.TimeoutError(),  # First attempt fails
                [sample_events[0]],  # Second attempt succeeds
            ]

            def mock_parser_class(brewery: Venue) -> AsyncMock:
                return mock_parser

            mock_get_parser.return_value = mock_parser_class

            events = await coordinator.scrape_all([test_breweries[0]])

            # Should succeed on retry
            assert len(events) == 1
            assert len(coordinator.get_errors()) == 0

            # Parser should have been called twice (initial + 1 retry)
            assert mock_parser.parse.call_count == 2

    @pytest.mark.asyncio
    async def test_retry_logic_max_retries_exceeded(
        self, coordinator: ScraperCoordinator, test_breweries: List[Venue]
    ) -> None:
        """Test retry logic when max retries are exceeded."""
        with patch(
            "around_the_grounds.scrapers.coordinator.ParserRegistry.get_parser"
        ) as mock_get_parser:
            # Parser always fails
            mock_parser = AsyncMock()
            mock_parser.parse.side_effect = asyncio.TimeoutError()

            def mock_parser_class(brewery: Venue) -> AsyncMock:
                return mock_parser

            mock_get_parser.return_value = mock_parser_class

            events = await coordinator.scrape_all([test_breweries[0]])

            # Should fail after all retries
            assert len(events) == 0
            assert len(coordinator.get_errors()) == 1

            # Parser should have been called max_retries times
            assert mock_parser.parse.call_count == coordinator.max_retries

    @pytest.mark.asyncio
    async def test_error_isolation(
        self,
        coordinator: ScraperCoordinator,
        test_breweries: List[Venue],
        sample_events: List[Event],
    ) -> None:
        """Test that errors in one brewery don't affect others."""
        with patch(
            "around_the_grounds.scrapers.coordinator.ParserRegistry.get_parser"
        ) as mock_get_parser:
            # First parser fails immediately
            mock_parser_1 = AsyncMock()
            mock_parser_1.parse.side_effect = ValueError("Parsing error")

            def mock_parser_class_1(brewery: Venue) -> AsyncMock:
                return mock_parser_1

            # Second parser succeeds
            mock_parser_2 = AsyncMock()
            mock_parser_2.parse.return_value = [sample_events[1]]

            def mock_parser_class_2(brewery: Venue) -> AsyncMock:
                return mock_parser_2

            mock_get_parser.side_effect = [mock_parser_class_1, mock_parser_class_2]

            events = await coordinator.scrape_all(test_breweries)

            # Second brewery should still succeed
            assert len(events) == 1
            assert events[0].venue_key == "test-brewery-2"

            # Should have one error for first brewery
            errors = coordinator.get_errors()
            assert len(errors) == 1
            assert errors[0].venue.key == "test-brewery-1"
            assert errors[0].error_type == "Parser Error"

    @pytest.mark.asyncio
    async def test_filter_and_sort_events(
        self, coordinator: ScraperCoordinator, test_breweries: List[Venue]
    ) -> None:
        """Test event filtering and sorting."""
        # The coordinator filters by the site local date (Pacific by default),
        # which differs from the container UTC date every evening Pacific time.
        now = now_in_site_timezone_naive("America/Los_Angeles")
        past_event = Event(
            venue_key="test",
            venue_name="Test",
            title="Past Event",
            date=now - timedelta(days=1),  # Yesterday
        )
        future_event_1 = Event(
            venue_key="test",
            venue_name="Test",
            title="Future Event 1",
            date=now + timedelta(days=2),  # Day after tomorrow
            start_time=now + timedelta(days=2, hours=12),
        )
        future_event_2 = Event(
            venue_key="test",
            venue_name="Test",
            title="Future Event 2",
            date=now + timedelta(days=1),  # Tomorrow
            start_time=now + timedelta(days=1, hours=12),
        )
        far_future_event = Event(
            venue_key="test",
            venue_name="Test",
            title="Far Future Event",
            date=now + timedelta(days=10),  # Too far in future
        )

        events = [past_event, future_event_1, future_event_2, far_future_event]
        filtered_events = coordinator._filter_and_sort_events(events)

        # Should only include events within next 7 days, sorted by date
        assert len(filtered_events) == 2
        assert (
            filtered_events[0].title == "Future Event 2"
        )  # Tomorrow (earlier)
        assert (
            filtered_events[1].title == "Future Event 1"
        )  # Day after tomorrow

    @pytest.mark.asyncio
    async def test_network_error_handling(
        self, coordinator: ScraperCoordinator, test_breweries: List[Venue]
    ) -> None:
        """Test handling of various network errors."""
        error_test_cases = [
            (asyncio.TimeoutError(), "Network Timeout"),
            (aiohttp.ClientError("Connection failed"), "Network Error"),
            (aiohttp.ClientError("HTTP 404 Not Found"), "Network Error"),
        ]

        for exception, expected_error_type in error_test_cases:
            with patch(
                "around_the_grounds.scrapers.coordinator.ParserRegistry.get_parser"
            ) as mock_get_parser:
                mock_parser = AsyncMock()
                mock_parser.parse.side_effect = exception

                def mock_parser_class(brewery: Venue) -> AsyncMock:
                    return mock_parser

                mock_get_parser.return_value = mock_parser_class

                coordinator.errors = []  # Reset errors
                events = await coordinator.scrape_all([test_breweries[0]])

                assert len(events) == 0
                assert len(coordinator.get_errors()) == 1
                assert coordinator.get_errors()[0].error_type == expected_error_type

    @pytest.mark.asyncio
    async def test_configuration_error_no_retry(
        self, coordinator: ScraperCoordinator, test_breweries: List[Venue]
    ) -> None:
        """Test that configuration errors don't trigger retries."""
        with patch(
            "around_the_grounds.scrapers.coordinator.ParserRegistry.get_parser"
        ) as mock_get_parser:
            # Parser registry throws KeyError (parser not found)
            mock_get_parser.side_effect = KeyError("Parser not found")

            events = await coordinator.scrape_all([test_breweries[0]])

            assert len(events) == 0
            assert len(coordinator.get_errors()) == 1
            assert coordinator.get_errors()[0].error_type == "Configuration Error"

            # Should only be called once (no retries for config errors)
            assert mock_get_parser.call_count == 1

    def test_scraping_error_creation(self) -> None:
        """Test ScrapingError creation and properties."""
        brewery = Venue("test", "Test Brewery", "https://example.com")
        error = ScrapingError(
            venue=brewery,
            error_type="Test Error",
            message="Test message",
            details="Test details",
        )

        assert error.venue == brewery
        assert error.error_type == "Test Error"
        assert error.message == "Test message"
        assert error.details == "Test details"
        assert isinstance(error.timestamp, datetime)

    def test_coordinator_initialization(self) -> None:
        """Test coordinator initialization with custom parameters."""
        coordinator = ScraperCoordinator(max_concurrent=10, timeout=60, max_retries=5)

        assert coordinator.max_concurrent == 10
        assert coordinator.timeout.total == 60
        assert coordinator.max_retries == 5
        assert coordinator.errors == []

    def test_has_errors(self, coordinator: ScraperCoordinator) -> None:
        """Test has_errors method."""
        # Initially no errors
        assert coordinator.has_errors() is False

        # Add an error
        brewery = Venue("test", "Test", "https://example.com")
        error = ScrapingError(brewery, "Test", "Test message")
        coordinator.errors.append(error)

        assert coordinator.has_errors() is True

    @pytest.mark.asyncio
    async def test_concurrent_processing(self, test_breweries: List[Venue]) -> None:
        """Test that breweries are processed concurrently."""
        coordinator = ScraperCoordinator(max_concurrent=2, max_retries=1)

        with patch(
            "around_the_grounds.scrapers.coordinator.ParserRegistry.get_parser"
        ) as mock_get_parser:
            # Create slow parsers to test concurrency
            async def slow_parse(
                session: aiohttp.ClientSession,
            ) -> List[Event]:
                await asyncio.sleep(0.1)  # Simulate slow parsing
                return []

            def create_slow_parser(brewery: Venue) -> AsyncMock:
                mock_parser = AsyncMock()
                mock_parser.parse = slow_parse
                return mock_parser

            mock_get_parser.return_value = create_slow_parser

            start_time = datetime.now()
            await coordinator.scrape_all(test_breweries)
            end_time = datetime.now()

            # Should complete in less time than sequential processing
            # (2 * 0.1s = 0.2s sequential, should be closer to 0.1s concurrent)
            duration = (end_time - start_time).total_seconds()
            assert duration < 0.15  # Allow some overhead

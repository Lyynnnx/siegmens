import io
import logging

from controller.LogSetup import configure_logger, log_if_enabled


class TestConfigureLogger:

    def test_existing_logger_is_used_as_is(self):
        logger = logging.getLogger("test.log_setup.existing")

        assert configure_logger(logger, "ignored") is logger

    def test_logger_adapter_is_used_as_is(self):
        adapter = logging.LoggerAdapter(logging.getLogger("test.log_setup.adapter"), {})

        assert configure_logger(adapter, "ignored") is adapter

    def test_stream_target_uses_the_given_format_and_level(self):
        stream = io.StringIO()
        logger = configure_logger(
            stream, "test.log_setup.stream", level=logging.INFO, fmt="%(levelname)s: %(message)s"
        )

        logger.debug("hidden")
        logger.info("shown")

        assert stream.getvalue() == "INFO: shown\n"

    def test_private_logger_does_not_reach_the_root_logger(self):
        seen: list[logging.LogRecord] = []

        class Collect(logging.Handler):
            def emit(self, record: logging.LogRecord) -> None:
                seen.append(record)

        root = logging.getLogger()
        collector = Collect()
        root.addHandler(collector)
        try:
            configure_logger(io.StringIO(), "test.log_setup.isolated").info("message")
        finally:
            root.removeHandler(collector)

        assert seen == []

    def test_same_name_twice_gives_independent_loggers(self):
        first_stream, second_stream = io.StringIO(), io.StringIO()
        first = configure_logger(first_stream, "test.log_setup.same", fmt="%(message)s")
        second = configure_logger(second_stream, "test.log_setup.same", fmt="%(message)s")

        second.info("only second")

        assert first is not second
        assert first_stream.getvalue() == ""
        assert second_stream.getvalue() == "only second\n"

    def test_none_target_writes_to_stderr(self, capsys):
        configure_logger(None, "test.log_setup.stderr", fmt="%(message)s").info("to stderr")

        captured = capsys.readouterr()

        assert captured.err == "to stderr\n"
        assert captured.out == ""


class TestLogIfEnabled:

    def test_none_logger_is_a_no_op(self):
        log_if_enabled(None, logging.ERROR, "ignored %s", "value")

    def test_disabled_level_writes_nothing(self):
        stream = io.StringIO()
        logger = configure_logger(
            stream, "test.log_setup.disabled", level=logging.WARNING, fmt="%(message)s"
        )

        log_if_enabled(logger, logging.INFO, "hidden")

        assert stream.getvalue() == ""

    def test_arguments_are_formatted_only_when_a_record_is_emitted(self):
        class CountingValue:
            def __init__(self) -> None:
                self.conversions = 0

            def __str__(self) -> str:
                self.conversions += 1
                return "value"

        stream = io.StringIO()
        logger = configure_logger(
            stream, "test.log_setup.lazy", level=logging.WARNING, fmt="%(message)s"
        )
        value = CountingValue()

        log_if_enabled(logger, logging.INFO, "got %s", value)
        assert value.conversions == 0

        log_if_enabled(logger, logging.WARNING, "got %s", value)
        assert value.conversions == 1
        assert stream.getvalue() == "got value\n"

    def test_keyword_arguments_reach_the_logger(self):
        stream = io.StringIO()
        logger = configure_logger(
            stream, "test.log_setup.kwargs", level=logging.ERROR, fmt="%(message)s"
        )

        try:
            raise ValueError("boom")
        except ValueError:
            log_if_enabled(logger, logging.ERROR, "failed", exc_info=True)

        assert "failed" in stream.getvalue()
        assert "ValueError: boom" in stream.getvalue()
# CODE-SIGNATURE v1 alg=RSA-PSS(MGF1-SHA512,salt=max)/SHA-512 key=d121a11cffdf03a40cbaf3d8aff5164e sha512=294125cbc570b890f42d1ee015039443a76073cdfa8da1d46f4afc9945c2504a879a078a74ead576744fe9ae4f45b281b18775a066a7c0bee1bc9c198409fa76 sig=nXWGJifmO5415RhLKcY5vwQNBi/C5wrfP3bvizTdIeH8vjEfdoDbkdWUe1EkpN2+RYJWUDxS5HSDkxgPK4V9CPn8S7F6SwwbsuW1oer5ABaWogvjTwEShWpKvLfgb+utIViKRFIpjClkKO6rcMi5iswV2ipiBaXhGUCY9dzUbFSBV9d0DJzvvq3UP5AXM3Q+vnjm2MJcWg+UfQIQDQMfZJ1jLvJpXAxnmuB3UfL9n/mA13aUJODESPv/5O0pl6TUF9GjHFobWngvMAyRH3PcDd0zu6jGfHI7jN/AoMfDEPTVP/8s3ZAQOYzFHKGP2wyl+T3qOGVN0OkJGcoOmg2x49sF1PSJYdSKVgbc0n5ZBICJ7EMzJfMMnVZTpzgAmRX/NCiiIAEgs6vCrZZzr38hx7yt/SkQ5ZOMYOfTFD8QSrXM4PatfXzrRvjFd8lUT917iDxR4GSZqkuNzeGFp4Gq3eWz5i7lH6fThtL2ogU1aR4KByEzUPfTb72kYIG2LCcmXaKm2h45/EuSdpwBx3+XHN3RoBaR9kuroBk09jcwc9LEhfN5J2VZ4dmHbRShcgFjOpyF3DwWYGsib0YPTeqWszzB2Mnz5RzNPRs+8Gr9yfi/4YteOmselGJNZtLuampFgb5/FK2dq5X5p7ECl9TdrppZHcBYR54cO5zqfi+unD+NVm3IEJjL1JYr/ywhjZ93gJK0+tzoA1S5NR2/ZS3vrGaRBpFz0DbNZoCyy5vROnGoHnXfWI1/15YFxCxqIjA/5IbZcC/63NW+k5ZQwb97BHbGCb7wTHUbh1seNk92O3uOsCLdpmYJy+XY4TY18mZziaAD7No2oJHRgy/eGKOrbrr4KZOnWDzotVjZWdj82RkyuvILAngHNcbM6kopQGjYkT+RBNt2v9JfbEstfLtqb2Xscky99coW5Vd6Wu8/0nffyXlrGATzyN8kMJjrhXd7Qw9pzq8uWIQT71v0oiNNL6WM4btA++2/AF0ExvcjG7HYt5l0e/7oKaz6dL8EvMyln8dFc1vPLEp1VQh9hRVSF+dm4y2tzYvNSYmnljtWpVAOQERUAbdQDzldLCqBal2z5+JYHHHMzDiOKXu+kpoQjeFJG487Azaxg8Yl+MTBgpfnqBCwW8hd/zwNKH4ATQ1YaW6gZj51CpjPm3pNtX0nwJFzEB99pWULPDvX1nmAf9BPRv334hAIhqc4WMvg+nXv1slcpyvrK/iQSf5aW0C1NNqmCMNY3u/d3RJiQa/0qeDMUQa81DT9FJJWeNZQU2Q4b/DHjIzAq6rux2fIKsWFFSpAfuQZwK0xiKWwi8hPfyKHPnBnoTBxcvttpGS6/xsyAf7NdXLmGfESpp3bayNFng==

from datetime import date

from underwriting.pipeline import Application, Inspection, review


def main() -> None:
    diner = Application("Maple Diner", reported_repair=date(2026, 11, 10))
    inspection = Inspection(date(2026, 11, 1), working=False)
    print(f"Example | {diner.restaurant} | {review(diner, inspection)}")


if __name__ == "__main__":
    main()

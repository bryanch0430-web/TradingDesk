"""Plants one row of every known kind in a copy of the made-up folder `base` and runs precheck.py on it."""

import shutil

import precheck
import probes

PLANTS = ("zero_volume", "zero_open", "day_off", "eps_contradiction", "old_item", "two_companies_one_filing")
PLANTS += ("after_midnight", "rate_file_starts_late", "bars_after_last_day", "ended_without_exchange")


def main() -> None:
    folder = probes.WORK / "folders/planted"
    shutil.rmtree(folder, ignore_errors=True)
    shutil.copytree(probes.BASE, folder)
    for name in PLANTS:
        f = probes.Folder(folder)
        getattr(probes, name)(f)
        f.save()
    precheck.main(folder)
    shutil.rmtree(folder)


if __name__ == "__main__":
    main()

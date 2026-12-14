import matplotlib

matplotlib.use("Agg")  # the CLI only writes plot files

from ade_insight.cli.app import main

if __name__ == "__main__":
    main()

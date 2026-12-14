import sys

sys.path.insert(0, "tests/review")
import rev_engine_m4b_detection as campaign

campaign.TRAIN = 6718110503
campaign.EVALUATE = 6718110627

if __name__ == "__main__":
    campaign.main()

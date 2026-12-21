import unittest

from core.reply_keyboard import (
    BTN_CANCEL_ACTIONS,
    BTN_CANCEL_SCAN,
    BTN_DISCOVERY,
    BTN_LINKS_UNVERIFIED,
    BTN_LINKS_VERIFIED,
    BTN_MENU,
    BTN_REPEAT_SCAN,
    BTN_REPEAT_SEARCH,
    BTN_SKIP_REPO,
    finished_reply_keyboard,
    main_reply_keyboard,
    scan_reply_keyboard,
)


def _labels(markup: dict) -> list[str]:
    return [button["text"] for row in markup["keyboard"] for button in row]


class ReplyKeyboardTests(unittest.TestCase):
    def test_all_reply_keyboards_are_persistent_and_resized(self) -> None:
        for markup in (main_reply_keyboard(), scan_reply_keyboard(), finished_reply_keyboard()):
            self.assertTrue(markup["is_persistent"])
            self.assertTrue(markup["resize_keyboard"])
            self.assertFalse(markup["one_time_keyboard"])
            self.assertIn("keyboard", markup)

    def test_main_reply_keyboard_contains_navigation_actions(self) -> None:
        labels = _labels(main_reply_keyboard())

        for label in (
            BTN_DISCOVERY,
            BTN_LINKS_VERIFIED,
            BTN_LINKS_UNVERIFIED,
            BTN_REPEAT_SCAN,
            BTN_REPEAT_SEARCH,
            BTN_MENU,
        ):
            self.assertIn(label, labels)

    def test_scan_reply_keyboard_contains_cancel_and_skip(self) -> None:
        labels = _labels(scan_reply_keyboard())

        self.assertIn(BTN_CANCEL_SCAN, labels)
        self.assertIn(BTN_SKIP_REPO, labels)

    def test_finished_reply_keyboard_contains_replay_menu_and_cancel(self) -> None:
        labels = _labels(finished_reply_keyboard())

        self.assertIn(BTN_REPEAT_SCAN, labels)
        self.assertIn(BTN_REPEAT_SEARCH, labels)
        self.assertIn(BTN_MENU, labels)
        self.assertIn(BTN_CANCEL_ACTIONS, labels)


if __name__ == "__main__":
    unittest.main()

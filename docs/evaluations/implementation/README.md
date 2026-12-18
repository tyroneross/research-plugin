# Check whether research leads to a workable configuration

Give each model one of the three prompts here in a fresh session. Hide the
scorer and other answers. Save the unchanged response as Markdown. Use the
same model, time and source budget in every condition. Score before revealing
the condition. For example, run this from the project root.

```sh
python3 scripts/check_implementation.py ux /path/to/blind/ux-*.md
```

Use image or signing for the other tasks. The checker reads the last line as
JSON and never executes generated code. A nonzero exit flags a failed case.
Each wrong field needs one edit. An unusable response needs a new configuration
and gets zero passes. The count measures potential corrections, not hours
saved or the behavior of a deployed product.

- For delayed horizontal tabs follow the [W3C keyboard pattern](https://www.w3.org/WAI/ARIA/apg/patterns/tabs/).
  Arrow focus wraps without fetching. Enter and Space activate. Re-enter on
  the selected tab and preserve vertical scrolling.
- For a [responsive image](https://developer.mozilla.org/en-US/docs/Web/HTML/Reference/Elements/picture),
  choose the crop by viewport width with wide starting at 600 CSS pixels.
  Offer the 2x candidate for dense screens. Browsers control actual downloads.
  The img element provides fallback and alternative text.
- For [signature verification](https://developer.mozilla.org/en-US/docs/Web/API/SubtleCrypto/verify),
  verify original bytes. Show the badge only for a resolved true result for
  the current file. Test stale results separately.

Review prose and citations separately. Blindly compare expected outcomes,
source fit, limitations and proposed checks. A perfect configuration does
not establish factual accuracy or measure actual developer rework.

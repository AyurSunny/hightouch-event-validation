---

## 📄 `jmeter/README.md`

```markdown
# JMeter Test Plan – HighTouch Event Validation

This folder contains the JMeter assets used to validate analytics events retrieved from HighTouch.

---

## Files

### `hightouch-event-validation.jmx`

This is the main JMeter test plan. It includes:

- One or more HTTP Requests responsible for calling the HighTouch API to fetch live events.
- A JSR223 component with Groovy logic that:
  - Parses the JSON response (e.g. `data.getLiveSourceEvents.events`).
  - Builds a global view of event usage (event name → total count).
  - Compares the actual events against a list of expected events.
  - Logs which events are present and which are missing.
  - Groups events by `userId` and logs, for each `userId`, all associated event names and their occurrence counts.

There are also JSR223 Assertions for both iOS and Android sources that are intentionally disabled. They are kept in the test plan for reference and can be re-enabled later if needed.

You can open this JMX file in JMeter GUI to:

- Configure HTTP endpoints, headers, and authentication.
- Modify or extend the Groovy logic.
- Adjust thread group settings (e.g. threads, ramp-up, loops).

---

### `expected-events.csv`

This CSV contains the expected event names, one per line. It is intended to serve as the source of truth for which events should be present in the HighTouch stream. The JSR223 logic can be wired (or already is wired) to reference this list when determining which events are missing.

You can update this file as new event types are introduced or if certain events are deprecated.

---

## Typical Workflow

1. Update `expected-events.csv` if new events are added to the product.
2. Open `hightouch-event-validation.jmx` in JMeter and confirm HTTP configuration.
3. Run the test locally or via CI.
4. Inspect `jmeter.log` (or the CI build artifacts) to see:
  - Which events are present and in what counts.
  - Which events are missing.
  - How events are distributed per `userId`.

This setup allows consistent, repeatable validation of the analytics event stream across environments.
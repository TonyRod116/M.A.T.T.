# Project decisions

## Conversation identity

The gateway stores the provider and original conversation ID. The phone keeps a single microphone, shows a destination before submitting, and can ask for clarification. English and Spanish dictation are supported. [Routing code](../gateway/conversations.py)

## Interrupted requests

A provider can receive a turn before its confirmation reaches the phone. Reconcile the original request ID before retrying. Isolate queues and history by conversation. [Integration tests](../tests/test_pilot.py)

## Release evidence

A mockup shows the intended interface. A native simulator run proves that the code compiles and opens. A physical iPhone checks the microphone, permissions and private connectivity. [TestFlight](../docs/TESTFLIGHT.md)

## Development memory

Beads stores task state and dependencies. This directory keeps decisions that can be checked against source, tests or release evidence. Private usage and conversation data stay in the local gateway.

# Sprint intelligence workflow

Generated from the workflow's edges by `scrum_master.agents.diagrams`. Do not edit it by hand.

Code computes the four metric groups at the same time. Each analyst (rounded) explains one
group, `gather` waits for all four, and the report writer's draft is checked by code. A draft
that fails is written again, at most three times, before code writes the summary itself.

```mermaid
flowchart TD
    __START__((start)) --> load_sprint[load_sprint]
    load_sprint -->|loaded| velocity_metrics[velocity_metrics]
    load_sprint -->|loaded| commitment_metrics[commitment_metrics]
    load_sprint -->|loaded| defects_metrics[defects_metrics]
    load_sprint -->|loaded| workload_metrics[workload_metrics]
    velocity_metrics --> velocity_analyst([velocity_analyst])
    velocity_analyst --> gather{{gather}}
    commitment_metrics --> commitment_analyst([commitment_analyst])
    commitment_analyst --> gather
    defects_metrics --> defects_analyst([defects_analyst])
    defects_analyst --> gather
    workload_metrics --> workload_analyst([workload_analyst])
    workload_analyst --> gather
    gather --> assemble_report[assemble_report]
    assemble_report --> write_report([write_report])
    write_report --> check_report[check_report]
    check_report -->|passed| publish[publish]
    check_report -->|retry| write_report
    check_report -->|failed| use_template[use_template]
    use_template --> publish
```

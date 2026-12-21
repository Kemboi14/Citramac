# Triage to next step: how CITRAMAC moves a client on

This page describes the process as the system now runs it, after the clinical
meeting of 18 December 2026 (task list item 34). It is meant for the clinical
team and for whoever maps the wider business processes (item 35). Each box names
the screen where that step happens.

```mermaid
flowchart TD
    A[Registration desk<br/>Routine registration] -->|identified client| F1[Consultation charge raised<br/>from the facility tariff]
    A -->|emergency arrival| T
    F1 --> T[Triage<br/>button reads Start until begun]

    T --> R{System evaluates the answers}
    R --> P[Recommended priority<br/>RED / ORANGE / YELLOW / GREEN]
    R --> REC[Recommended assessments<br/>tagged 'recommended' in Section N]

    REC --> N{Clinician, Section N}
    N -->|ticks and assigns a named person| TASK[Registered as tasks]
    N -->|not needed| WHY[Reason recorded, 10+ characters]

    T --> ADM{Admission considered?<br/>admission assessment or ward bed}
    ADM -->|yes| BEL[Belongings check<br/>who, items removed, where stored]
    ADM -->|no| SIGNCHK

    TASK --> SIGNCHK
    WHY --> SIGNCHK
    BEL --> SIGNCHK{Before signing}
    SIGNCHK --> C1[Recommendations discussed]
    SIGNCHK --> C2[Client agrees to proceed and pay]
    C1 --> S[Sign triage]
    C2 --> S

    S -->|tasks raised and client agreed| F2[Assessment charge<br/>less the day's consultation]
    S --> PCA[Priority Clinical Actions stop<br/>one link per open assessment]
    S --> CP[Care plan<br/>each task joins its care-plan action]

    PCA -->|safety plan| SP[Safety planning<br/>sign, or record 'unable to establish' and revisit within 7 days]
    PCA -->|withdrawal / medical / psychiatric| INT[Interventions modules]
    PCA -->|admission assessment| IP[Inpatient admission]
    IP -->|same facility day| W[Assessment charge waived]
    PCA --> INTAKE[Comprehensive intake]
```

## Rules behind the arrows

- **Sign-off gate.** Each recommended assessment must be assigned to a named
  person before triage is signed, or the clinician says why it is not needed.
  Being assigned is enough; it does not have to be completed first (owner's
  decision, 21 December 2026).
- **No duplicate tasks.** A review already registered in Section N is not
  raised a second time when the triage is signed.
- **Belongings** are checked only when admission is being considered.
- **Fees** come from Org Admin → Service tariff ("Consultation", "Assessment").
  No amount is fixed in the software.
- **Where the person waits** lists the facility's own waiting areas
  (Org Admin → Wards & beds → Waiting areas).

## Still to settle in the pilot

- Moving the journey ("subway") line to the top of the client view, with
  registration as its first stop (items 36 and 21).
- The client status terms (Admitted, Outpatient, Follow-up, Discharged),
  which are in use now but provisional (item 5).

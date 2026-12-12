# Empty ontology semantic review

Each row shows the class created for a SQL table, including the class label, literal properties and FK-derived relationships. Target tables appear in parentheses.

For each row, check whether the label describes the entity, whether a linking table should be represented as a class or a relationship, and whether the property names and relationship directions express the intended meaning. Review identifier columns separately from descriptive attributes. The tables expose the generated decisions for human review. They record no semantic verdict.

## cmt_structured

[Generated Turtle](empty_cmt_structured.ttl)

| SQL table | Generated class label | Literal properties | Object properties and target class |
| --- | --- | --- | --- |
| `Acceptance` | **Acceptance** | `ID`, `TYPE` | — |
| `Administrator` | **Administrator** | — | `ID` → **Person** (`Person`), `acceptPaper` → **Paper** (`Paper`) |
| `Bid` | **Bid** | `ID` | `adjustedBy` → **Person** (`Person`), `hasBid_Inv` → **Paper** (`Paper`) |
| `Conference` | **Conference** | `ID`, `siteURL`, `acceptsHardcopySubmissions`, `logoURL`, `date`, `name`, `reviewsPerPaper` | — |
| `Document` | **Document** | `ID` | — |
| `Paper` | **Paper** | `paperID`, `title`, `TYPE` | `ID` → **Document** (`Document`), `acceptedBy` → **Administrator** (`Administrator`), `rejectedBy` → **Administrator** (`Administrator`), `hasAuthor` → **Person** (`Person`), `hasDecision` → **Acceptance** (`Acceptance`), `readByMeta-Reviewer` → **Person** (`Person`) |
| `Person` | **Person** | `ID`, `name`, `email`, `is_user`, `is_Reviewer`, `is_Author`, `is_Co-author`, `TYPE` | `assignedByReviewer` → **Person** (`Person`) |
| `Preference` | **Preference** | `ID` | — |
| `ProgramCommittee` | **Programcommittee** | `ID`, `label` | — |
| `ProgramCommitteeChair` | **Programcommitteechair** | `maxPapers` | `ID` → **Person** (`Person`), `addedBy` → **Administrator** (`Administrator`) |
| `ProgramCommitteeMember` | **Programcommitteemember** | `maxPapers` | `ID` → **Person** (`Person`), `addedBy` → **Administrator** (`Administrator`) |
| `Review` | **Review** | `comment`, `TYPE` | `ID` → **Document** (`Document`), `writtenBy` → **Person** (`Person`) |
| `SubjectArea` | **Subjectarea** | `ID` | — |
| `assignReviewer` | **Assignreviewer** | — | `Administrator` → **Administrator** (`Administrator`), `Reviewer` → **Person** (`Person`) |
| `assignedTo` | **Assignedto** | — | `Paper` → **Paper** (`Paper`), `Reviewer` → **Person** (`Person`) |
| `co-writePaper` | **CoWritepaper** | — | `Paper` → **Paper** (`Paper`), `Co-author` → **Person** (`Person`) |
| `detailsEnteredBy` | **Detailsenteredby** | — | `Administrator` → **Administrator** (`Administrator`), `Conference` → **Conference** (`Conference`) |
| `enableVirtualMeeting` | **Enablevirtualmeeting** | — | `Administrator` → **Administrator** (`Administrator`), `Conference` → **Conference** (`Conference`) |
| `endReview` | **Endreview** | — | `ProgramCommitteeChair` → **Programcommitteechair** (`ProgramCommitteeChair`), `Review` → **Review** (`Review`) |
| `enterReviewCriteria` | **Enterreviewcriteria** | — | `Administrator` → **Administrator** (`Administrator`), `Conference` → **Conference** (`Conference`) |
| `finalizePaperAssignment` | **Finalizepaperassignment** | — | `Administrator` → **Administrator** (`Administrator`), `Conference` → **Conference** (`Conference`) |
| `hardcopyMailingManifestsP` | **Hardcopymailingmanifestsp** | — | `Conference` → **Conference** (`Conference`), `Administrator` → **Administrator** (`Administrator`) |
| `hasConferenceMember` | **Hasconferencemember** | — | `Conference` → **Conference** (`Conference`), `ConferenceMember` → **Person** (`Person`) |
| `hasConflictOfInterest` | **Hasconflictofinterest** | — | `Document` → **Document** (`Document`), `Person` → **Person** (`Person`) |
| `hasProgramCommitteeMember` | **Hasprogramcommitteemember** | `ProgramCommitteeMember` | `ProgramCommittee` → **Programcommittee** (`ProgramCommittee`) |
| `hasSubjectArea` | **Hassubjectarea** | — | `Paper` → **Paper** (`Paper`), `SubjectArea` → **Subjectarea** (`SubjectArea`) |
| `markConflictOfInterest` | **Markconflictofinterest** | `ConferenceMember` | `Paper` → **Paper** (`Paper`) |
| `paperAssignmentToolsRunBy` | **Paperassignmenttoolsrunby** | — | `Conference` → **Conference** (`Conference`), `Administrator` → **Administrator** (`Administrator`) |
| `readByReviewer` | **Readbyreviewer** | — | `Paper` → **Paper** (`Paper`), `Reviewer` → **Person** (`Person`) |
| `reviewerBiddingStartedBy` | **Reviewerbiddingstartedby** | — | `Conference` → **Conference** (`Conference`), `Administrator` → **Administrator** (`Administrator`) |
| `setMaxPapers` | **Setmaxpaper** | `ProgramCommitteeMember` | `Administrator` → **Administrator** (`Administrator`) |
| `submitPaper` | **Submitpaper** | — | `Paper` → **Paper** (`Paper`), `Author` → **Person** (`Person`) |

## sigkdd_renamed

[Generated Turtle](empty_sigkdd_renamed.ttl)

| SQL table | Generated class label | Literal properties | Object properties and target class |
| --- | --- | --- | --- |
| `abstracts` | **Abstract** | `title` | `id` → **Document** (`documents`) |
| `acm_sigkdds` | **AcmSigkdd** | `id` | — |
| `author_deadline_author_notificat` | **AuthorDeadlineAuthorNotificat** | — | `aid` → **Author** (`authors`), `did` → **DeadlineAuthorNotificat** (`deadline_author_notificats`) |
| `author_paper_students` | **AuthorPaperStudent** | — | `id` → **Author** (`authors`) |
| `author_papers` | **AuthorPaper** | — | `id` → **Author** (`authors`) |
| `authors` | **Author** | — | `id` → **Speaker** (`speakers`) |
| `award_author` | **AwardAuthor** | — | `author` → **Author** (`authors`), `award` → **Award** (`awards`) |
| `awards` | **Award** | `id` | — |
| `best_applications_paper_as` | **BestApplicationsPaperA** | — | `id` → **Award** (`awards`) |
| `best_paper_awards_committs` | **BestPaperAwardsCommitt** | — | `award` → **Award** (`awards`), `id` → **Committee** (`committees`) |
| `best_research_paper_awards` | **BestResearchPaperAward** | — | `id` → **Award** (`awards`) |
| `best_student_paper_awards` | **BestStudentPaperAward** | — | `id` → **Award** (`awards`) |
| `best_student_paper_suppors` | **BestStudentPaperSuppor** | — | `id` → **Sponzor** (`sponzors`) |
| `bronze_supporters` | **BronzeSupporter** | — | `id` → **Sponzor** (`sponzors`) |
| `committees` | **Committee** | `id` | `ref` → **Conference** (`conferences`), `committee` → **Conference** (`conferences`) |
| `conference_halls` | **ConferenceHall** | — | `id` → **Place** (`places`) |
| `conferences` | **Conference** | `id`, `start_conference`, `city_conference`, `name_conference`, `end_conference` | `holded` → **AcmSigkdd** (`acm_sigkdds`) |
| `deadline_abstract_submiss` | **DeadlineAbstractSubmiss** | — | `id` → **Deadline** (`deadlines`) |
| `deadline_author_notificats` | **DeadlineAuthorNotificat** | — | `id` → **Deadline** (`deadlines`) |
| `deadline_document` | **DeadlineDocument** | — | `deadline` → **Deadline** (`deadlines`), `document` → **Document** (`documents`) |
| `deadline_paper_submissions` | **DeadlinePaperSubmission** | — | `id` → **Deadline** (`deadlines`) |
| `deadlines` | **Deadline** | `id`, `date` | `designed` → **AcmSigkdd** (`acm_sigkdds`) |
| `documents` | **Document** | `id` | — |
| `e_mails` | **Email** | `value` | `person` → **Person** (`persons`) |
| `exhibitors` | **Exhibitor** | — | `id` → **Sponzor** (`sponzors`) |
| `fees` | **Fee** | `id`, `currency`, `price` | — |
| `general_chairs` | **GeneralChair** | — | `id` → **Organizator** (`organizators`) |
| `gold_supporters` | **GoldSupporter** | — | `id` → **Sponzor** (`sponzors`) |
| `hotels` | **Hotel** | — | `id` → **Place** (`places`) |
| `invited_speakers` | **InvitedSpeaker** | — | `id` → **Speaker** (`speakers`) |
| `listeners` | **Listener** | — | `id` → **Person** (`persons`) |
| `main_offices` | **MainOffice** | — | `id` → **Place** (`places`) |
| `organizators` | **Organizator** | — | `id` → **Person** (`persons`) |
| `organizing_committee_membs` | **OrganizingCommitteeMemb** | — | `id` → **Organizator** (`organizators`) |
| `organizing_committees` | **OrganizingCommittee** | — | `id` → **Committee** (`committees`) |
| `paper_author` | **PaperAuthor** | — | `aid` → **Author** (`authors`), `pid` → **Paper** (`papers`) |
| `papers` | **Paper** | `title` | `id` → **Document** (`documents`) |
| `persons` | **Person** | `id`, `nation`, `name` | — |
| `place_person` | **PlacePerson** | — | `person` → **Person** (`persons`), `place` → **Place** (`places`) |
| `places` | **Place** | `id`, `lat`, `long`, `street`, `postal_code` | — |
| `platinum_supporters` | **PlatinumSupporter** | — | `id` → **Sponzor** (`sponzors`) |
| `program_chairs` | **ProgramChair** | — | `id` → **Organizator** (`organizators`) |
| `program_committee_members` | **ProgramCommitteeMember** | — | `id` → **Organizator** (`organizators`) |
| `program_committees` | **ProgramCommittee** | `label` | `id` → **Committee** (`committees`) |
| `registration_fee_person` | **RegistrationFeePerson** | — | `pid` → **Person** (`persons`), `rid` → **RegistrationFee** (`registration_fees`) |
| `registration_fees` | **RegistrationFee** | — | `id` → **Fee** (`fees`) |
| `registration_non_members` | **RegistrationNonMember** | — | `id` → **RegistrationFee** (`registration_fees`) |
| `registration_sigkdd_members` | **RegistrationSigkddMember** | — | `id` → **RegistrationFee** (`registration_fees`) |
| `registration_sigmod_members` | **RegistrationSigmodMember** | — | `id` → **RegistrationFee** (`registration_fees`) |
| `registration_students` | **RegistrationStudent** | — | `id` → **RegistrationFee** (`registration_fees`) |
| `reviews` | **Review** | `internal_id`, `text` | `id` → **Document** (`documents`), `ref` → **Document** (`documents`), `review` → **Document** (`documents`) |
| `silver_supporters` | **SilverSupporter** | — | `id` → **Sponzor** (`sponzors`) |
| `speaker_document` | **SpeakerDocument** | — | `did` → **Document** (`documents`), `sid` → **Speaker** (`speakers`) |
| `speakers` | **Speaker** | — | `id` → **Person** (`persons`) |
| `sponzor_acm_sigkdd` | **SponzorAcmSigkdd** | — | `aid` → **AcmSigkdd** (`acm_sigkdds`), `sid` → **Sponzor** (`sponzors`) |
| `sponzor_fees` | **SponzorFee** | — | `id` → **Fee** (`fees`) |
| `sponzors` | **Sponzor** | `name_sponsor` | `id` → **Person** (`persons`) |
| `webmasters` | **Webmaster** | — | `id` → **Organizator** (`organizators`) |

## northwind

[Generated Turtle](empty_northwind.ttl)

| SQL table | Generated class label | Literal properties | Object properties and target class |
| --- | --- | --- | --- |
| `categories` | **Categorie** | `category_id`, `category_name`, `description`, `picture` | — |
| `customer_customer_demo` | **CustomerCustomerDemo** | — | `customer_type_id` → **CustomerDemographic** (`customer_demographics`), `customer_id` → **Customer** (`customers`) |
| `customer_demographics` | **CustomerDemographic** | `customer_type_id`, `customer_desc` | — |
| `customers` | **Customer** | `customer_id`, `company_name`, `contact_name`, `contact_title`, `address`, `city`, `region`, `postal_code`, `country`, `phone`, `fax` | — |
| `employee_territories` | **EmployeeTerritorie** | — | `employee_id` → **Employee** (`employees`), `territory_id` → **Territorie** (`territories`) |
| `employees` | **Employee** | `employee_id`, `last_name`, `first_name`, `title`, `title_of_courtesy`, `birth_date`, `hire_date`, `address`, `city`, `region`, `postal_code`, `country`, `home_phone`, `extension`, `photo`, `notes`, `photo_path` | `reports_to` → **Employee** (`employees`) |
| `order_details` | **OrderDetail** | `unit_price`, `quantity`, `discount` | `order_id` → **Order** (`orders`), `product_id` → **Product** (`products`) |
| `orders` | **Order** | `order_id`, `order_date`, `required_date`, `shipped_date`, `freight`, `ship_name`, `ship_address`, `ship_city`, `ship_region`, `ship_postal_code`, `ship_country` | `customer_id` → **Customer** (`customers`), `employee_id` → **Employee** (`employees`), `ship_via` → **Shipper** (`shippers`) |
| `products` | **Product** | `product_id`, `product_name`, `quantity_per_unit`, `unit_price`, `units_in_stock`, `units_on_order`, `reorder_level`, `discontinued` | `category_id` → **Categorie** (`categories`), `supplier_id` → **Supplier** (`suppliers`) |
| `region` | **Region** | `region_id`, `region_description` | — |
| `shippers` | **Shipper** | `shipper_id`, `company_name`, `phone` | — |
| `suppliers` | **Supplier** | `supplier_id`, `company_name`, `contact_name`, `contact_title`, `address`, `city`, `region`, `postal_code`, `country`, `phone`, `fax`, `homepage` | — |
| `territories` | **Territorie** | `territory_id`, `territory_description` | `region_id` → **Region** (`region`) |
| `us_states` | **UsState** | `state_id`, `state_name`, `state_abbr`, `state_region` | — |

## chinook

[Generated Turtle](empty_chinook.ttl)

| SQL table | Generated class label | Literal properties | Object properties and target class |
| --- | --- | --- | --- |
| `album` | **Album** | `album_id`, `title` | `artist_id` → **Artist** (`artist`) |
| `artist` | **Artist** | `artist_id`, `name` | — |
| `customer` | **Customer** | `customer_id`, `first_name`, `last_name`, `company`, `address`, `city`, `state`, `country`, `postal_code`, `phone`, `fax`, `email` | `support_rep_id` → **Employee** (`employee`) |
| `employee` | **Employee** | `employee_id`, `last_name`, `first_name`, `title`, `birth_date`, `hire_date`, `address`, `city`, `state`, `country`, `postal_code`, `phone`, `fax`, `email` | `reports_to` → **Employee** (`employee`) |
| `genre` | **Genre** | `genre_id`, `name` | — |
| `invoice` | **Invoice** | `invoice_id`, `invoice_date`, `billing_address`, `billing_city`, `billing_state`, `billing_country`, `billing_postal_code`, `total` | `customer_id` → **Customer** (`customer`) |
| `invoice_line` | **InvoiceLine** | `invoice_line_id`, `unit_price`, `quantity` | `invoice_id` → **Invoice** (`invoice`), `track_id` → **Track** (`track`) |
| `media_type` | **MediaType** | `media_type_id`, `name` | — |
| `playlist` | **Playlist** | `playlist_id`, `name` | — |
| `playlist_track` | **PlaylistTrack** | — | `playlist_id` → **Playlist** (`playlist`), `track_id` → **Track** (`track`) |
| `track` | **Track** | `track_id`, `name`, `composer`, `milliseconds`, `bytes`, `unit_price` | `album_id` → **Album** (`album`), `genre_id` → **Genre** (`genre`), `media_type_id` → **MediaType** (`media_type`) |

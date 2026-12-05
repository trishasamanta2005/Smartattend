SmartAttend – Student Attendance Management System

1. Project Overview

SmartAttend is a web-based Student Attendance Management System developed to simplify and digitize the process of recording, managing, monitoring, and calculating student attendance.

The system allows teachers to record daily attendance for their assigned subjects, while administrators manage teacher accounts and student records.

It automatically calculates monthly and cumulative attendance percentages and determines examination eligibility based on a minimum attendance requirement of 75%.

2. Objectives

- To digitize the traditional attendance recording process.
- To maintain centralized student attendance records.
- To reduce manual calculation errors.
- To calculate monthly and cumulative attendance percentages automatically.
- To identify students who meet the minimum 75% attendance requirement.
- To provide separate administrative and teacher access.
- To make attendance reports easier to access and manage.

3. Technology Stack

Component| Technology
Frontend| HTML5, CSS3, JavaScript
Backend| Python
Backend Framework| Flask
Database| SQLite
Template Engine| Jinja2
Development Environment| Google Antigravity
Version Control| Git and GitHub

4. System Architecture

SmartAttend follows a three-layer web application architecture.

A. Presentation Layer (Frontend)

- HTML5 provides the structure of the website.
- CSS3 handles styling and responsive layouts.
- JavaScript provides interactive functionality.
- Users interact with the application through the browser.

B. Application Layer (Backend)

- Python and Flask handle application logic and routing.
- Authentication and access control are managed by the backend.
- Attendance records are processed and calculated.
- Monthly and cumulative attendance percentages are generated.
- Examination eligibility is determined using the 75% threshold.

C. Database Layer

- SQLite stores application data persistently.
- Student information and teacher accounts are maintained.
- Attendance sessions and individual attendance records are stored.
- Reports are generated using stored database records.

Architecture Flow

Browser / User Interface
↓
HTML + CSS + JavaScript
↓
Flask Application (Python Backend)
↓
Application Logic and Attendance Calculations
↓
SQLite Database
↓
Processed Data and Reports
↓
Browser / User Interface
### System Architecture Diagram

```mermaid
flowchart TB
    subgraph USERS["USER LAYER"]
        A["Administrator"]
        T["Teacher"]
    end

    subgraph FRONTEND["PRESENTATION LAYER - FRONTEND"]
        B["Web Browser"]
        C["HTML5"]
        D["CSS3"]
        E["JavaScript"]
        F["Login and Dashboard Interface"]
    end

    subgraph BACKEND["APPLICATION LAYER - PYTHON FLASK"]
        G["Flask Application"]
        H["User Authentication"]
        I["Student and Teacher Management"]
        J["Attendance Management"]
        K["Attendance Calculation"]
        L["Reports and Eligibility Checking"]
    end

    subgraph DATABASE["DATABASE LAYER - SQLITE"]
        M[("Student Records")]
        N[("Teacher Accounts")]
        O[("Subject Details")]
        P[("Attendance Records")]
    end

    A --> B
    T --> B
    B --> C
    B --> D
    B --> E
    C --> F
    D --> F
    E --> F
    F <--> G

    G --> H
    G --> I
    G --> J
    G --> K
    G --> L

    H <--> N
    I <--> M
    I <--> N
    J <--> P
    J <--> O
    K --> P
    L --> P
    L --> M

    L --> G
    G --> F
    F --> B
```

5. Main Modules and Features

5.1 Administrator Module

- Administrator registration during initial setup.
- Secure administrator login.
- Dashboard with system overview.
- Creation and management of teacher accounts.
- Assignment of subjects to teachers.
- Editing teacher information.
- Password reset and account activation/deactivation.
- Administrator account settings.

5.2 Teacher Module

- Secure teacher login.
- Subject-specific attendance management.
- Access to attendance reports for all subjects.
- Restricted editing permissions based on assigned subjects.

5.3 Student Management

- Student registration.
- Storage of student name, registration number, roll number, class, and section.
- Student search and management.
- Prevention of duplicate registration numbers.

5.4 Attendance Management

- Daily attendance recording.
- Subject-wise attendance.
- Date and period-based attendance sessions.
- Present and absent status marking.
- Editing previously saved attendance.
- Cancellation and restoration of attendance sessions.
- Prevention of duplicate attendance sessions.

5.5 Attendance Reports

- Monthly attendance reports.
- Cumulative attendance reports.
- Subject-wise attendance calculations.
- Automatic calculation of attended and conducted classes.

5.6 Examination Eligibility

- Subject-wise eligibility checking.
- Automatic attendance percentage calculation.
- Minimum eligibility requirement of 75%.
- Identification of eligible and ineligible students.

5.7 Additional Features

- Dark and light mode.
- Dashboard and summary information.
- Search and filtering functionality.
- Attendance correction history.

6. Attendance Calculation

Attendance percentage is calculated using the following formula:

Attendance Percentage = (Classes Attended / Total Classes Conducted) × 100

Monthly attendance is calculated using the records of the selected month.

Cumulative attendance is calculated using the total attended classes divided by the total conducted classes over the applicable period.

The minimum examination eligibility requirement is 75% for each subject individually.

7. Database Management

SmartAttend uses SQLite as its database management system.

The database maintains information related to:

- Administrator accounts.
- Teacher accounts.
- Student records.
- Attendance sessions.
- Individual student attendance.
- Attendance correction records.

The database ensures that attendance information remains available across application sessions.

8. Installation and Execution

Prerequisites

- Python installed on the system.
- Git (optional, for version control).
- A code editor such as Google Antigravity or Visual Studio Code.

Steps to Run the Project

Step 1: Clone or download the project repository.

Step 2: Open the project folder in the terminal.

Step 3: Create a virtual environment:

python -m venv .venv

Step 4: Activate the virtual environment on Windows:

.\.venv\Scripts\Activate.ps1

Step 5: Install the required dependencies:

pip install -r requirements.txt

Step 6: Run the Flask application:

python app.py

Step 7: Open the following address in a web browser:

http://127.0.0.1:5000/

Complete the initial administrator setup if this is the first time the application is being used.

9. Advantages

- Reduces manual attendance management.
- Improves accuracy in attendance calculations.
- Provides centralized student records.
- Supports subject-wise attendance monitoring.
- Saves time for teachers and administrators.
- Makes examination eligibility checking easier.

10. Future Enhancements

- Permanent cloud deployment.
- Student login portal.
- Automated attendance notifications.
- Exportable attendance reports.
- Additional analytics and visual reports.
- Integration with other academic management systems.

11. Conclusion

SmartAttend provides a digital solution for managing student attendance efficiently. By combining a Flask-based backend, an interactive web interface, and an SQLite database, the system simplifies attendance recording, report generation, and examination eligibility calculations.

The project demonstrates the practical application of web development, database management, authentication, and programming logic in solving a real-world academic problem.

---

Project Name: SmartAttend
Project Type: Web-Based Student Attendance Management System
Backend: Python Flask
Database: SQLite
Eligibility Threshold: 75%
